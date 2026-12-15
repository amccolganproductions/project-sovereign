"""
arrivals_probe.py — Offline probe for Arrivals Epic Part V (Arrival Logic, Receptions & API).

Covers:
  1. A1 Castle Arrival & Chamber: offline interior materialization on an unvisited
     NPC fort, lord_of_fort + appointed governor cascade, 'castle_guest' lodging
     booking, door_locks chamber access & night privacy, and untouched player
     (pid)-[:SLEEPS_AT]->(home_bed).
  2. A1 Night Quiet -> Morning Cry & Host Model Decision: 23:00 banked-hall
     ambient narration without burning hall_cried; 09:00 herald.cry_arrival once
     with HAS_MET still False; reaction_lane.CLIENT_OVERRIDE mock LLM testing
     'keep_waiting' (wait_until_min = now + 60), 'greet' (idle_engine._note(host)
     ['search'] hunts pid, HAS_MET still False until face-to-face), and 'snub'
     (host_snubbed = True); CLIENT_OVERRIDE = None deterministic NO_LLM fallback
     with zero canned speech; departure cleanup of 'castle_guest' booking.
  3. A2 Court Visitors, guests.py Non-Clobber, Epic C Seam, Opinion Math,
     7-Day Catch-Up Equivalence & NPC Parity:
       - 'noble', 'envoy' (diplomacy envoys + finance missions list 'embassy'),
         'guest' (guests.tick -> guests.close preserving court_arrivals), and
         'seeker' (depart_day clamped to today + 90).
       - Gate hedge knight (reason='hedge_knight', ref_id='knight_offer:...')
         produces zero court_arrivals rows.
       - Epic C covert spy ('spy_on_realm' without cover / unannounced=True)
         produces zero cry, zero word.send_word, zero court_arrivals; spy with
         cover_kind='seeker' announces only the cover.
       - Awake in hall -> cry (mid-parley active_parley_members untouched);
         outside hall / away -> steward word.send_word(scope='household').
       - receive_visitor (+4 prompt / +1 late OPINION_OF, HAS_MET + KNOWS_NAME,
         word_ev_id delivered, ESTEEM_OF untouched).
       - delegate_visitor (-2 ruler/envoy, 0 commoner/seeker).
       - 3-day / departure ignore (-5 unaddressed noble & seeker when lord at
         seat >= 1440 min; 0 when lord away or seeker hired into service).
       - 7-day catch-up equivalence (7 x daily_sweep(d) == 1 x daily_sweep(d0+7)).
       - NPC parity (player awake in NPC Great Hall hears visitor cry, zero
         player court_arrivals rows).

Run via runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe arrivals_probe
"""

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
        "REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
        "(the live world must never be opened by a probe)."
    )
    sys.exit(2)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu_stmt_cache  # noqa: E402

kuzu_stmt_cache.install()

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


class _MockMsg:
    def __init__(self, content: str):
        self.content = content
        self.reasoning_content = ""


class _MockChoice:
    def __init__(self, content: str):
        self.message = _MockMsg(content)


class _MockResp:
    def __init__(self, content: str):
        self.choices = [_MockChoice(content)]


class _MockCompletions:
    def __init__(self, responder):
        self._responder = responder
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        payload = self._responder(kwargs)
        return _MockResp(json.dumps(payload))


class _MockChat:
    def __init__(self, responder):
        self.completions = _MockCompletions(responder)


class _MockClient:
    def __init__(self, responder):
        self.chat = _MockChat(responder)


def _edge_score(conn, frm, to, table):
    rows = ph.rows(
        conn,
        f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r.score",
        {"a": frm, "b": to},
    )
    return int(rows[0][0]) if rows and rows[0][0] is not None else None


def _set_opinion(conn, frm, to, val):
    conn.execute(
        "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
        {"a": frm, "b": to},
    )
    if val != 0:
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
            {"a": frm, "b": to, "s": int(val)},
        )


def _clear_met_and_name(conn, a, b):
    # Kuzu refuses an undirected DELETE: one directed delete each way.
    conn.execute(
        "MATCH (x:Character {id: $a})-[r:HAS_MET]->(y:Character {id: $b}) DELETE r",
        {"a": a, "b": b},
    )
    conn.execute(
        "MATCH (x:Character {id: $b})-[r:HAS_MET]->(y:Character {id: $a}) DELETE r",
        {"a": a, "b": b},
    )
    conn.execute(
        "MATCH (x:Character {id: $a})-[r:KNOWS_NAME]->(y:Character {id: $b}) DELETE r",
        {"a": a, "b": b},
    )


def _has_met(conn, a, b) -> bool:
    return bool(
        ph.rows(
            conn,
            "MATCH (x:Character {id: $a})-[:HAS_MET]-(y:Character {id: $b}) "
            "RETURN y.id ORDER BY y.id LIMIT 1",
            {"a": a, "b": b},
        )
    )


def _knows_name(conn, a, b) -> bool:
    return bool(
        ph.rows(
            conn,
            "MATCH (x:Character {id: $a})-[:KNOWS_NAME]->(y:Character {id: $b}) "
            "RETURN y.id ORDER BY y.id LIMIT 1",
            {"a": a, "b": b},
        )
    )


def _sleep_bed_of(conn, cid) -> str:
    r = ph.rows(
        conn,
        "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
        {"c": cid},
    )
    return str(r[0][0]) if r else ""


def _set_located_in(conn, locations, cid, loc_id):
    locations[cid] = loc_id
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": cid})
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": loc_id},
    )


def _discover_cast(conn, pid, home_fort):
    """Find living, available NPC rulers at distinct forts and living non-ruler commoners on ANY world."""
    from db import arrivals, deeds, guests, lieges

    trav = arrivals._travelling_set(conn)
    intimates = set()
    for rel_name in ("MARRIED_TO", "IS_LOVER", "CONCUBINE_OF"):
        try:
            for (ocid,) in ph.rows(
                conn,
                f"MATCH (a:Character {{id: $p}})-[:{rel_name}]-(b:Character) RETURN b.id ORDER BY b.id",
                {"p": pid},
            ):
                if ocid:
                    intimates.add(str(ocid))
        except Exception:
            pass

    def _usable(cid: str) -> bool:
        if not cid or cid == pid or cid in trav:
            return False
        if not arrivals._is_alive(conn, cid):
            return False
        if (deeds.age_now(conn, cid) or 0) < 14:
            return False
        if guests._is_captive(conn, cid) or guests._in_field(conn, cid):
            return False
        if arrivals._in_service_of_lord(conn, cid, pid):
            return False
        return True

    fort_rows = ph.rows(
        conn,
        "MATCH (f:LocationNode) WHERE f.type = 'Fortification' AND f.id <> $hf "
        "RETURN f.id ORDER BY f.id",
        {"hf": home_fort},
    )
    npc_rulers = []
    seen_rulers = {pid}
    for (fid,) in fort_rows:
        hcid, _ = arrivals.lord_of_fort(conn, str(fid))
        if hcid and hcid not in seen_rulers and lieges.is_ruler(conn, hcid) and _usable(str(hcid)):
            seen_rulers.add(hcid)
            has_struct = bool(
                ph.rows(
                    conn,
                    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                    "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
                    {"f": str(fid)},
                )
            )
            at_war = 1 if guests._at_war_with(conn, pid, str(hcid)) else 0
            npc_rulers.append((at_war, 1 if has_struct else 0, str(fid), str(hcid)))
            if len(npc_rulers) >= 16:
                break
    npc_rulers.sort()
    npc_rulers = [(fid, hcid) for _aw, _hs, fid, hcid in npc_rulers[:6]]

    raw_commoners = [
        str(r[0])
        for r in ph.rows(
            conn,
            "MATCH (c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_noble, false) = false "
            "AND NOT 'Player' IN c.roles "
            "AND coalesce(c.serves_cid, '') <> $p "
            "AND coalesce(c.council_of, '') <> $p "
            "RETURN c.id ORDER BY c.id LIMIT 160",
            {"p": pid},
        )
    ]
    ranked_commoners = []
    seen_commoners = set()
    for cid in raw_commoners:
        if cid in seen_commoners or cid in intimates or lieges.is_ruler(conn, cid) or not _usable(cid):
            continue
        seen_commoners.add(cid)
        ranked_commoners.append((1 if guests._at_war_with(conn, pid, cid) else 0, cid))
    if len(ranked_commoners) < 12:
        for (rcid,) in ph.rows(
            conn,
            "MATCH (c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND NOT 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id LIMIT 160",
        ):
            cid = str(rcid)
            if cid in seen_commoners or cid in intimates or lieges.is_ruler(conn, cid) or not _usable(cid):
                continue
            seen_commoners.add(cid)
            ranked_commoners.append((1 if guests._at_war_with(conn, pid, cid) else 0, cid))
    ranked_commoners.sort()
    commoners = [cid for _aw, cid in ranked_commoners]
    return npc_rulers, commoners


def run_a1_probe(conn, locations, pid, home_fort, npc_rulers, commoners):
    import arrivals_api
    import tick_engine
    import war_api
    from db import (
        arrivals,
        door_locks,
        drama_engine,
        guests,
        herald,
        idle_engine,
        lodging,
        reaction_lane,
    )

    war_api._conn = conn
    arrivals_api.configure(conn)

    npc_fort, host_cid = npc_rulers[0]
    gov_cand = commoners[0]
    bystander = commoners[1]

    # Ensure host_cid is enriched (non-placeholder adult) and located at npc_fort.
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
        {"c": host_cid},
    )
    _set_located_in(conn, locations, host_cid, npc_fort)

    # Strip any pre-existing interior Room & Structure nodes under npc_fort on this copy
    # to prove offline interior materialization from an unvisited fort.
    for (rid,) in ph.rows(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
        "WHERE s.type = 'Structure' AND r.type = 'Room' RETURN r.id ORDER BY r.id",
        {"f": npc_fort},
    ):
        for (ccid,) in ph.rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode {id: $r}) RETURN c.id ORDER BY c.id",
            {"r": str(rid)},
        ):
            _set_located_in(conn, locations, str(ccid), npc_fort)
        conn.execute("MATCH (r:LocationNode {id: $r}) DETACH DELETE r", {"r": str(rid)})
    for (sid,) in ph.rows(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id",
        {"f": npc_fort},
    ):
        for (ccid,) in ph.rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) RETURN c.id ORDER BY c.id",
            {"s": str(sid)},
        ):
            _set_located_in(conn, locations, str(ccid), npc_fort)
        conn.execute("MATCH (s:LocationNode {id: $s}) DETACH DELETE s", {"s": str(sid)})

    home_bed_before = _sleep_bed_of(conn, pid)
    today_ord = int(guests._today_ord(conn))
    day_noon = today_ord * 1440 + 12 * 60

    # --- 1. A1 Castle Arrival, Offline Materialization, Governor & Guest Chamber ---
    arrivals.on_player_arrival(conn, pid, npc_fort, day_noon)
    pv = guests.load_state(conn).get("player_visit") or {}
    keep_id = pv.get("keep_id") or ""
    great_hall_id = pv.get("great_hall_id") or ""

    check(
        "A1.1 unmaterialized NPC fort materializes Keep + Great Hall offline",
        bool(keep_id and great_hall_id),
        f"keep={keep_id}, hall={great_hall_id}",
    )
    check(
        "A1.2 lord_of_fort resolves living NPC ruler via CAPITAL_LOCATION/CONTAINS",
        pv.get("host_cid") == host_cid and pv.get("receiver_cid") == host_cid,
        str(pv),
    )

    # Test appointed governor cascade when host is away on road.
    host_titles = ph.rows(
        conn,
        "MATCH (c:Character {id: $h})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id",
        {"h": host_cid},
    )
    test_tid = str(host_titles[0][0]) if host_titles else ""
    if test_tid:
        conn.execute(
            "MATCH (g:Character {id: $g}), (t:TitleNode {id: $t}) "
            "CREATE (g)-[:GOVERNS {since_day: $d}]->(t)",
            {"g": gov_cand, "t": test_tid, "d": today_ord},
        )
        _set_located_in(conn, locations, gov_cand, keep_id)
        conn.execute(
            "MATCH (g:GameState) SET g.journeys = $j",
            {"j": json.dumps([{"v": 2, "kind": "npc_visit", "char_id": host_cid, "party": {"leader": host_cid}}])},
        )
        h_res, g_res = arrivals.lord_of_fort(conn, npc_fort)
        rcv_away = arrivals.resolve_hall_receiver(conn, npc_fort, day_noon)
        check(
            "A1.3 governor_of resolves castellan and receives in absent lord's stead",
            h_res == host_cid
            and g_res == gov_cand
            and rcv_away.get("receiver_cid") == gov_cand
            and rcv_away.get("host_away_reason") == "travelling",
            str(rcv_away),
        )
        conn.execute("MATCH (g:GameState) SET g.journeys = '[]'")
        conn.execute(
            "MATCH (g:Character {id: $g})-[r:GOVERNS]->(t:TitleNode {id: $t}) DELETE r",
            {"g": gov_cand, "t": test_tid},
        )

    # Re-run on_player_arrival with host at home.
    _set_located_in(conn, locations, host_cid, keep_id)
    arrivals.on_player_arrival(conn, pid, npc_fort, day_noon)
    pv = guests.load_state(conn).get("player_visit") or {}
    stays = lodging.stays_of(keep_id, pid, day_noon, conn=conn)
    cg_stays = [b for b in stays if b.get("lodging") == "castle_guest" and b.get("structure_id") == keep_id]
    check(
        "A1.4 castle_guest chamber booked in GameState.lodging at price 0",
        len(cg_stays) == 1 and bool(pv.get("chamber_room_name")),
        str(stays),
    )

    chamber_name = pv.get("chamber_room_name") or ""
    ch_rows = ph.rows(
        conn,
        "MATCH (k:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' AND r.name = $n RETURN r.id ORDER BY r.id LIMIT 1",
        {"k": keep_id, "n": chamber_name},
    )
    chamber_rid = str(ch_rows[0][0]) if ch_rows else ""
    night_23 = today_ord * 1440 + 23 * 60
    _set_located_in(conn, locations, pid, chamber_rid)
    allowed_pid, _, _ = door_locks.door_state(conn, {"id": pid}, chamber_rid, night_23, locations=locations)
    allowed_other, _, _ = door_locks.door_state(
        conn, {"id": bystander}, chamber_rid, night_23, locations=locations
    )
    check(
        "A1.5 door_locks grants player guest-chamber access and bars strangers at night while occupied",
        bool(chamber_rid and allowed_pid and not allowed_other),
        f"chamber={chamber_rid}, pid={allowed_pid}, other={allowed_other}",
    )
    check(
        "A1.6 player's home SLEEPS_AT bed is completely unchanged",
        _sleep_bed_of(conn, pid) == home_bed_before,
        f"before={home_bed_before}, after={_sleep_bed_of(conn, pid)}",
    )

    # --- 2. Night Quiet -> Morning Cry & Host Model Decisions ---
    cry_calls = []
    orig_cry = getattr(herald, "cry_arrival", None)

    def _spy_cry(c_, fid_, scid_, nmin_, *, kind):
        cry_calls.append((str(fid_), str(scid_), int(nmin_), str(kind)))
        if callable(orig_cry):
            try:
                return orig_cry(c_, fid_, scid_, nmin_, kind=kind)
            except Exception:
                pass
        return {"crier_cid": "", "stand_in": True, "heard": [host_cid]}

    herald.cry_arrival = _spy_cry
    try:
        _clear_met_and_name(conn, pid, host_cid)
        tick_engine.drain_ambient()
        _set_located_in(conn, locations, pid, great_hall_id)

        arrivals.on_hall_entry(conn, pid, great_hall_id, night_23)
        pv_night = guests.load_state(conn).get("player_visit") or {}
        amb_night = tick_engine.drain_ambient()
        check(
            "A1.7 entering Great Hall at 23:00 queues quiet banked-hall narration and does NOT cry",
            not pv_night.get("hall_cried")
            and bool(pv_night.get("night_noted"))
            and len(cry_calls) == 0
            and any("banked and quiet" in line for line in amb_night),
            f"pv={pv_night}, amb={amb_night}, cries={cry_calls}",
        )

        # Morning 09:00 with mock LLM on reaction_lane.CLIENT_OVERRIDE.
        morning_9 = (today_ord + 1) * 1440 + 9 * 60
        ph.set_clock(conn, 9 * 60)
        next_act = {"act": "keep_waiting", "stance": "guarded", "reasoning": "he is busy with tallies"}
        mock_client = _MockClient(lambda _kw: dict(next_act, line=""))
        reaction_lane.CLIENT_OVERRIDE = mock_client
        with reaction_lane._lock:
            reaction_lane._queue.clear()
            reaction_lane._results.clear()
            reaction_lane._done.clear()
            reaction_lane._asked.clear()

        res_hall = arrivals.on_hall_entry(conn, pid, great_hall_id, morning_9)
        pv_morn = guests.load_state(conn).get("player_visit") or {}
        check(
            "A1.8 morning 09:00 hall entry fires herald.cry_arrival(kind='player') once and keeps HAS_MET False",
            bool(res_hall.get("cried_player"))
            and bool(pv_morn.get("hall_cried"))
            and len(cry_calls) == 1
            and cry_calls[0][3] == "player"
            and not _has_met(conn, pid, host_cid),
            f"res={res_hall}, cries={cry_calls}",
        )

        # Second hall entry does not double-cry.
        res_hall_2 = arrivals.on_hall_entry(conn, pid, great_hall_id, morning_9 + 5)
        check(
            "A1.9 re-entering Great Hall does not double-cry",
            not res_hall_2.get("cried_player") and len(cry_calls) == 1,
        )

        # Execute 'keep_waiting' through reaction_lane take -> claim -> run_job -> apply_pending.
        taken = reaction_lane.take(conn, morning_9)
        check("A1.10 host_arrival reaction_lane packet built", taken is not None)
        if taken is not None:
            entry, packet = taken
            check(
                "A1.11 Opus prompt packet contains WHAT HAS COME TO YOU and zero 'None' leaks",
                "WHAT HAS COME TO YOU:" in packet["user"] and "None" not in packet["user"],
                packet["user"],
            )
            reaction_lane.claim(entry, morning_9)
            reaction_lane.run_job(mock_client, entry, packet)
            reaction_lane.apply_pending(conn, live={"fort_id": npc_fort, "locations": locations, "player_id": pid, "now_min": morning_9})
        pv_wait = guests.load_state(conn).get("player_visit") or {}
        check(
            "A1.12 keep_waiting sets wait_until_min = now + 60 and wait_count = 1",
            pv_wait.get("host_decision") == "keep_waiting"
            and int(pv_wait.get("wait_count") or 0) == 1
            and int(pv_wait.get("wait_until_min") or 0) == morning_9 + 60,
            str(pv_wait),
        )

        # Advance 61 min -> re-queue -> mock LLM returns 'greet'.
        next_act.update({"act": "greet", "stance": "welcoming", "reasoning": "courtesy is owed a neighbour"})
        idle_engine._note(host_cid).pop("search", None)
        locations.pop(host_cid, None)  # prove unplaced host seeds into non-hall keep room and walks down
        arrivals.on_hall_entry(conn, pid, great_hall_id, morning_9 + 61)
        taken2 = reaction_lane.take(conn, morning_9 + 61)
        if taken2 is not None:
            e2, p2 = taken2
            reaction_lane.claim(e2, morning_9 + 61)
            reaction_lane.run_job(mock_client, e2, p2)
            reaction_lane.apply_pending(
                conn,
                live={"fort_id": npc_fort, "locations": locations, "player_id": pid, "now_min": morning_9 + 61},
            )
        pv_greet = guests.load_state(conn).get("player_visit") or {}
        search_note = idle_engine._note(host_cid).get("search") or {}
        check(
            "A1.13 greet marks host_decided and starts _begin_search hunting pid without premature HAS_MET",
            pv_greet.get("host_decided") is True
            and pv_greet.get("host_decision") == "greet"
            and bool(search_note.get("is_player"))
            and search_note.get("t_cid") == pid
            and not _has_met(conn, pid, host_cid),
            f"pv={pv_greet}, search={search_note}",
        )

        # Fresh visit testing mock LLM 'snub'.
        idle_engine._note(host_cid).pop("search", None)
        arrivals.on_player_arrival(conn, pid, npc_fort, morning_9 + 120)
        next_act.update({"act": "snub", "stance": "disdainful", "reasoning": "an unwelcome guest"})
        arrivals.on_hall_entry(conn, pid, great_hall_id, morning_9 + 125)
        taken3 = reaction_lane.take(conn, morning_9 + 125)
        if taken3 is not None:
            e3, p3 = taken3
            reaction_lane.claim(e3, morning_9 + 125)
            reaction_lane.run_job(mock_client, e3, p3)
            reaction_lane.apply_pending(
                conn,
                live={"fort_id": npc_fort, "locations": locations, "player_id": pid, "now_min": morning_9 + 125},
            )
        pv_snub = guests.load_state(conn).get("player_visit") or {}
        check(
            "A1.14 snub sets host_snubbed=True and leaves host away from hall",
            pv_snub.get("host_snubbed") is True
            and pv_snub.get("host_decided") is True
            and pv_snub.get("host_decision") == "snub"
            and "search" not in idle_engine._note(host_cid)
            and locations.get(host_cid) != great_hall_id,
            str(pv_snub),
        )

        # Save-reload & single LLM failure recovery: persisted decision_queued_seq or
        # a failed reaction_lane.ask(None) must never wedge the host's decision.
        arrivals.on_player_arrival(conn, pid, npc_fort, morning_9 + 140)
        _set_located_in(conn, locations, pid, great_hall_id)
        arrivals.on_hall_entry(conn, pid, great_hall_id, morning_9 + 145)
        arrivals.save_arrivals_state(
            conn,
            lambda s: (s.get("player_visit") or {}).__setitem__("decision_queued_seq", 0),
        )
        reaction_lane.reset()
        reaction_lane.CLIENT_OVERRIDE = mock_client
        arrivals.pump_visit(conn, pid, morning_9 + 146)
        taken_reload = reaction_lane.take(conn, morning_9 + 146)
        taken_retry = None
        if taken_reload is not None:
            e_rel, p_rel = taken_reload
            reaction_lane.claim(e_rel, morning_9 + 146)
            fail_client = _MockClient(lambda _kw: (_ for _ in ()).throw(RuntimeError("llm timeout")))
            reaction_lane.run_job(fail_client, e_rel, p_rel)
            arrivals.pump_visit(conn, pid, morning_9 + 147)
            taken_retry = reaction_lane.take(conn, morning_9 + 147)
            if taken_retry is not None:
                e_ret, p_ret = taken_retry
                next_act.update({"act": "snub", "stance": "disdainful", "reasoning": "still unwelcome"})
                reaction_lane.claim(e_ret, morning_9 + 147)
                reaction_lane.run_job(mock_client, e_ret, p_ret)
                reaction_lane.apply_pending(
                    conn,
                    live={"fort_id": npc_fort, "locations": locations, "player_id": pid, "now_min": morning_9 + 147},
                )
        pv_recov = guests.load_state(conn).get("player_visit") or {}
        check(
            "A1.14b save reload (empty reaction_lane + persisted decision_queued_seq) and single LLM failure both re-queue and decide",
            taken_reload is not None
            and taken_retry is not None
            and pv_recov.get("host_decided") is True
            and pv_recov.get("host_decision") == "snub",
            f"reload={taken_reload is not None}, retry={taken_retry is not None}, pv={pv_recov}",
        )

        # Offline NO_LLM fallback (CLIENT_OVERRIDE = None): deterministic, zero canned speech.
        reaction_lane.CLIENT_OVERRIDE = None
        _set_opinion(conn, host_cid, pid, -50)
        tick_engine.drain_ambient()
        arrivals.on_player_arrival(conn, pid, npc_fort, morning_9 + 180)
        cry_before = len(cry_calls)
        arrivals.on_hall_entry(conn, pid, great_hall_id, morning_9 + 185)
        pv_nollm = guests.load_state(conn).get("player_visit") or {}
        amb_nollm = tick_engine.drain_ambient()
        check(
            "A1.15 NO_LLM deterministic fallback decides snub on low opinion with zero canned speech",
            len(cry_calls) == cry_before + 1
            and pv_nollm.get("host_decision") == "snub"
            and pv_nollm.get("host_snubbed") is True
            and amb_nollm == [],
            f"pv={pv_nollm}, amb={amb_nollm}",
        )
        _set_opinion(conn, host_cid, pid, 0)

        # Departure back to home_fort cancels castle_guest booking and clears player_visit.
        _set_located_in(conn, locations, pid, home_fort)
        arrivals.check_player_departure(conn, pid)
        stays_after = [
            b for b in lodging.stays_of(keep_id, pid, morning_9 + 200, conn=conn)
            if b.get("lodging") == "castle_guest"
        ]
        check(
            "A1.16 player departure cancels castle_guest booking and clears player_visit",
            stays_after == [] and guests.load_state(conn).get("player_visit") is None,
            f"stays={stays_after}, pv={guests.load_state(conn).get('player_visit')}",
        )
    finally:
        reaction_lane.CLIENT_OVERRIDE = None
        if orig_cry is not None:
            herald.cry_arrival = orig_cry
        else:
            delattr(herald, "cry_arrival")


def run_a2_probe(conn, locations, pid, home_fort, npc_rulers, commoners, work_dir, src_db):
    import arrivals_api
    import mainref
    import war_api
    from db import (
        arrivals,
        diplomacy,
        drama_engine,
        finance_engine,
        guests,
        herald,
        lieges,
        noble_travel,
        seekers,
        word,
    )

    war_api._conn = conn
    arrivals_api.configure(conn)

    _, home_hall = arrivals.ensure_host_castle_interior(conn, home_fort)
    home_bed = _sleep_bed_of(conn, pid) or home_fort
    check("A2.0 player seat Great Hall exists", bool(home_hall), home_hall)

    today_ord = int(guests._today_ord(conn))
    day_10 = today_ord * 1440 + 10 * 60

    noble_v1 = npc_rulers[1][1]
    noble_v2 = npc_rulers[2][1] if len(npc_rulers) > 2 else npc_rulers[0][1]
    sender_ruler = npc_rulers[0][1]
    envoy_dip = commoners[2]
    envoy_emb = commoners[3]
    guest_cid = commoners[4]
    seeker_1 = commoners[5]
    seeker_2 = commoners[6]
    hk_cid = commoners[7]
    spy_covert = commoners[8]
    spy_cover = commoners[9]

    cry_calls = []
    orig_cry = getattr(herald, "cry_arrival", None)

    def _spy_cry(c_, fid_, scid_, nmin_, *, kind):
        cry_calls.append((str(fid_), str(scid_), int(nmin_), str(kind)))
        return {"crier_cid": "", "stand_in": True, "heard": [pid]}

    herald.cry_arrival = _spy_cry
    orig_live_main = mainref.live_main
    try:
        # 1. Gate hedge knight creates zero court_arrivals rows.
        guests.lodge(conn, home_fort, hk_cid, reason="hedge_knight", ref_id=f"knight_offer:{hk_cid}")
        cmap = guests.load_state(conn).get("court_arrivals") or {}
        check(
            "A2.1 gate hedge knight creates zero court_arrivals rows",
            all(r.get("visitor_cid") != hk_cid for r in cmap.values()),
            str(cmap),
        )

        # 2. Epic C covert spy_on_realm creates zero cry, zero word, zero court_arrivals;
        #    spy with cover_kind='seeker' announces only the cover.
        fst = finance_engine._load_state(conn) or {}
        missions = list(fst.get("missions") or [])
        missions.append({
            "id": "mis_spy_covert_1",
            "kind": "spy_on_realm",
            "officer_cid": spy_covert,
            "state": "active",
        })
        missions.append({
            "id": "mis_spy_cover_2",
            "kind": "spy_on_realm",
            "officer_cid": spy_cover,
            "cover_kind": "seeker",
            "state": "active",
        })
        missions.append({
            "id": "mis_embassy_3",
            "kind": "embassy",
            "officer_cid": envoy_emb,
            "ruler_cid": sender_ruler,
            "state": "active",
        })
        fst["missions"] = missions
        finance_engine._save_state(conn, fst)

        drama_engine.ensure_schema(conn)
        _set_located_in(conn, locations, pid, home_hall)
        words_before = len(word._open_items(conn))
        cries_before = len(cry_calls)

        v_covert = {"leader": spy_covert, "dest": home_fort, "mission_id": "mis_spy_covert_1", "reason": "errand"}
        k_covert = arrivals.kind_for_visit(conn, v_covert)
        arrivals.place_quiet_arrival(conn, v_covert, home_fort)
        arrivals.on_visitor_arrival(conn, spy_covert, home_fort, day_10, kind="noble")
        words_after = len(word._open_items(conn))
        cmap = guests.load_state(conn).get("court_arrivals") or {}
        check(
            "A2.2 covert spy_on_realm produces zero cry, zero word, and zero court_arrivals",
            k_covert is None
            and len(cry_calls) == cries_before
            and words_after == words_before
            and all(r.get("visitor_cid") != spy_covert for r in cmap.values())
            and locations.get(spy_covert) == home_hall,
            f"kind={k_covert}, cries={len(cry_calls) - cries_before}, words={words_after - words_before}",
        )

        v_cover = {"leader": spy_cover, "dest": home_fort, "mission_id": "mis_spy_cover_2", "reason": "errand"}
        k_cover = arrivals.kind_for_visit(conn, v_cover)
        conn.execute("MATCH (g:GameState) SET g.noble_visits = $v", {"v": json.dumps([v_cover])})
        arrivals.on_visitor_arrival(conn, spy_cover, home_fort, day_10, kind=k_cover or "seeker")
        st_api = arrivals_api.arrivals_state(room_id=home_hall)
        rec_cover = next((r for r in st_api["receptions"] if r["visitor_cid"] == spy_cover), None)
        check(
            "A2.3 spy_on_realm with cover_kind='seeker' announces only the cover with zero spy leak",
            k_cover == "seeker"
            and rec_cover is not None
            and rec_cover["kind"] == "seeker"
            and rec_cover["seeking_service"] is True
            and "spy" not in json.dumps(rec_cover).lower(),
            str(rec_cover),
        )

        # 3. Noble arrival while player is awake & mid-parley in Great Hall:
        #    cries aloud and leaves active_parley_members untouched.
        class _FakeMain:
            def __init__(self):
                self.conn = conn
                self.character_locations = locations
                self.active_parley_members = {pid, commoners[0]}

        fake_m = _FakeMain()
        mainref.live_main = lambda: fake_m
        _set_located_in(conn, locations, pid, home_hall)
        _clear_met_and_name(conn, pid, noble_v1)
        _set_opinion(conn, noble_v1, pid, 10)
        esteem_before = _edge_score(conn, noble_v1, pid, "ESTEEM_OF")

        cries_before = len(cry_calls)
        conn.execute(
            "MATCH (g:GameState) SET g.noble_visits = $v",
            {"v": json.dumps([{"leader": noble_v1, "dest": home_fort, "reason": "visit_liege", "depart_day": today_ord + 4}])},
        )
        arrivals.on_visitor_arrival(conn, noble_v1, home_fort, day_10, kind="noble")
        aid_noble1 = f"arr|{noble_v1}|{today_ord}"
        rec_n1 = (guests.load_state(conn).get("court_arrivals") or {}).get(aid_noble1) or {}
        check(
            "A2.4 visitor arriving while lord is awake in hall fires cry and leaves active_parley_members untouched",
            len(cry_calls) == cries_before + 1
            and cry_calls[-1][1] == noble_v1
            and cry_calls[-1][3] == "noble"
            and rec_n1.get("cried_in_hall") is True
            and fake_m.active_parley_members == {pid, commoners[0]},
            str(rec_n1),
        )
        mainref.live_main = orig_live_main

        # Prompt reception (+4 OPINION_OF, HAS_MET + KNOWS_NAME, ESTEEM_OF untouched).
        rcv_res = arrivals.receive_visitor(conn, pid, aid_noble1, day_10 + 120)
        check(
            "A2.5 prompt receive_visitor (<= 24h) bumps OPINION_OF +4, forms HAS_MET & KNOWS_NAME, leaves ESTEEM_OF untouched",
            rcv_res.get("ok") is True
            and rcv_res.get("opinion_delta") == 4
            and _edge_score(conn, noble_v1, pid, "OPINION_OF") == 14
            and _edge_score(conn, noble_v1, pid, "ESTEEM_OF") == esteem_before
            and _has_met(conn, pid, noble_v1)
            and _knows_name(conn, pid, noble_v1),
            str(rcv_res),
        )

        # 4. Envoy arrival while lord is outside Great Hall -> steward word.send_word;
        #    entering Great Hall cries envoy and marks word delivered; late reception -> +1.
        _set_located_in(conn, locations, pid, home_bed)
        dst = diplomacy.load_state(conn) or {}
        dst.setdefault("envoys", {})["dip_env_1"] = {
            "envoy_cid": envoy_dip,
            "from_ruler": sender_ruler,
        }
        diplomacy.save_state(conn, dst)
        v_dip = {"leader": envoy_dip, "dest": home_fort, "mission_id": "dip_env_1", "reason": "errand"}
        v_emb = {"leader": envoy_emb, "dest": home_fort, "mission_id": "mis_embassy_3", "reason": "errand"}
        check(
            "A2.6 kind_for_visit classifies both diplomacy envoys and finance missions list embassies as 'envoy'",
            arrivals.kind_for_visit(conn, v_dip) == "envoy"
            and arrivals.kind_for_visit(conn, v_emb) == "envoy",
        )

        conn.execute("MATCH (g:GameState) SET g.noble_visits = $v", {"v": json.dumps([v_dip, v_emb])})
        _set_opinion(conn, envoy_dip, pid, 0)
        _set_opinion(conn, envoy_emb, pid, 0)
        arrivals.on_visitor_arrival(conn, envoy_dip, home_fort, day_10, kind="envoy")
        arrivals.on_visitor_arrival(conn, envoy_emb, home_fort, day_10, kind="envoy")

        aid_env_dip = f"arr|{envoy_dip}|{today_ord}"
        aid_env_emb = f"arr|{envoy_emb}|{today_ord}"
        rec_ed = (guests.load_state(conn).get("court_arrivals") or {}).get(aid_env_dip) or {}
        wev_id = rec_ed.get("word_ev_id") or ""
        wrec_open = ((word._load(conn, wev_id) or {}).get("word") or {}) if wev_id else {}
        check(
            "A2.7 visitor arriving while lord is outside hall queues steward word.send_word(scope='household')",
            not rec_ed.get("cried_in_hall")
            and bool(wev_id)
            and wrec_open.get("state") == "pending"
            and wrec_open.get("scope") == "household",
            f"rec={rec_ed}, word={wrec_open}",
        )

        # Walking into Great Hall cries un-cried pending visitors and marks steward word delivered.
        _set_located_in(conn, locations, pid, home_hall)
        hall_post = arrivals_api.arrivals_hall(arrivals_api.HallBody(room_id=home_hall))
        wrec_deliv = ((word._load(conn, wev_id) or {}).get("word") or {}) if wev_id else {}
        check(
            "A2.8 POST /api/arrivals/hall cries pending visitors and marks steward word 'delivered'",
            envoy_dip in (hall_post.get("cried_visitors") or [])
            and wrec_deliv.get("state") == "delivered",
            f"hall={hall_post.get('cried_visitors')}, word={wrec_deliv}",
        )

        # Late reception (> 1440 min) -> +1 OPINION_OF.
        rcv_late = arrivals.receive_visitor(conn, pid, aid_env_dip, day_10 + 1500)
        check(
            "A2.9 late receive_visitor (> 24h) bumps OPINION_OF +1",
            rcv_late.get("ok") is True
            and rcv_late.get("opinion_delta") == 1
            and _edge_score(conn, envoy_dip, pid, "OPINION_OF") == 1,
            str(rcv_late),
        )

        # Delegate ('Leave to the steward') -> -2 for envoy & titled ruler, 0 for commoner & seeker.
        del_env = arrivals.delegate_visitor(conn, pid, aid_env_emb, day_10 + 60)
        _set_opinion(conn, noble_v2, pid, 5)
        arrivals.on_visitor_arrival(conn, noble_v2, home_fort, day_10, kind="noble")
        del_rul = arrivals.delegate_visitor(conn, pid, f"arr|{noble_v2}|{today_ord}", day_10 + 60)

        # Seeker with stay_days=9999 -> depart_day clamped to today + 90; delegate -> 0 penalty.
        conn.execute(
            "MATCH (g:GameState) SET g.noble_visits = $v",
            {"v": json.dumps([{"leader": seeker_1, "dest": home_fort, "reason": "seek_service", "depart_day": today_ord + 9999}])},
        )
        _set_opinion(conn, seeker_1, pid, 0)
        arrivals.on_visitor_arrival(conn, seeker_1, home_fort, day_10, kind="seeker")
        aid_seek1 = f"arr|{seeker_1}|{today_ord}"
        rec_s1 = (guests.load_state(conn).get("court_arrivals") or {}).get(aid_seek1) or {}
        del_seek = arrivals.delegate_visitor(conn, pid, aid_seek1, day_10 + 60)
        check(
            "A2.10 seeker depart_day clamps to today + 90 (SEASON_DAYS) rather than 9999",
            int(rec_s1.get("depart_day") or 0) == today_ord + int(seekers.SEASON_DAYS),
            str(rec_s1),
        )
        check(
            "A2.11 delegate_visitor applies -2 OPINION_OF for ruler/envoy and 0 for seeker/commoner",
            del_env.get("opinion_delta") == -2
            and _edge_score(conn, envoy_emb, pid, "OPINION_OF") == -2
            and del_rul.get("opinion_delta") == -2
            and _edge_score(conn, noble_v2, pid, "OPINION_OF") == 3
            and del_seek.get("opinion_delta") == 0
            and _edge_score(conn, seeker_1, pid, "OPINION_OF") is None,
            f"env={del_env}, rul={del_rul}, seek={del_seek}",
        )

        # 5. guests.py ceremony guest non-clobber across guests.tick -> guests.close.
        gst = guests.load_state(conn)
        g_mid = f"guest_feast_test_{guest_cid}"
        gst.setdefault("guests", {})[g_mid] = {
            "mission_id": g_mid,
            "event_id": "feast_test",
            "host_id": pid,
            "host_fort_id": home_fort,
            "cid": guest_cid,
            "name": "Ceremony Guest",
            "home_fort": npc_rulers[0][0],
            "road_days": 0,
            "invite_day": today_ord,
            "depart_day": today_ord,
            "arrive_target_day": today_ord,
            "event_day_ord": today_ord + 2,
            "inst_id": "",
            "status": "accepted",
            "reason": "feast",
            "word_sent": False,
            "road_built": False,
        }
        guests.save_state(conn, gst)
        guests.tick(conn, abs_minute=day_10)
        aid_guest = f"arr|{guest_cid}|{today_ord}"
        cmap_after_tick = guests.load_state(conn).get("court_arrivals") or {}
        check(
            "A2.12 guests.tick creates & preserves court_arrivals without stale-dict wipe",
            aid_guest in cmap_after_tick and cmap_after_tick[aid_guest].get("kind") == "guest",
            str(cmap_after_tick.get(aid_guest)),
        )
        _set_opinion(conn, guest_cid, pid, 0)
        del_guest = arrivals.delegate_visitor(conn, pid, aid_guest, day_10 + 30)
        guests.close(conn, "feast_test", today_ord=today_ord + 1, why="completed")
        cmap_after_close = guests.load_state(conn).get("court_arrivals") or {}
        check(
            "A2.13 guests.close preserves court_arrivals and marks departed cleanly (commoner delegate=0)",
            del_guest.get("opinion_delta") == 0
            and aid_guest in cmap_after_close
            and cmap_after_close[aid_guest].get("state") == "departed",
            str(cmap_after_close.get(aid_guest)),
        )

        # 6. 3-day / departure ignore math: -5 for unaddressed noble & seeker when lord at seat;
        #    0 when seeker hired into service or lord away on road.
        d_base = today_ord + 10
        arrivals.save_arrivals_state(conn, lambda s: (s.__setitem__("court_arrivals", {}), s.__setitem__("arrivals_cursor_day", d_base)))
        _set_opinion(conn, noble_v1, pid, 0)
        _set_opinion(conn, seeker_2, pid, 0)
        _set_opinion(conn, spy_cover, pid, 0)
        arrivals.on_visitor_arrival(conn, noble_v1, home_fort, d_base * 1440 + 600, kind="noble")
        arrivals.on_visitor_arrival(conn, seeker_2, home_fort, d_base * 1440 + 600, kind="seeker")
        arrivals.on_visitor_arrival(conn, spy_cover, home_fort, d_base * 1440 + 600, kind="seeker")

        # Hire spy_cover into pid's service directly without clicking 'Receive them'.
        conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $p", {"c": spy_cover, "p": pid})
        arrivals.daily_sweep(conn, d_base + 3)
        cmap_snub = guests.load_state(conn).get("court_arrivals") or {}
        check(
            "A2.14 3-day ignore applies -5 OPINION_OF to unaddressed noble & seeker, and 0 to hired seeker",
            _edge_score(conn, noble_v1, pid, "OPINION_OF") == -5
            and _edge_score(conn, seeker_2, pid, "OPINION_OF") == -5
            and _edge_score(conn, spy_cover, pid, "OPINION_OF") is None
            and cmap_snub[f"arr|{spy_cover}|{d_base}"].get("state") == "received",
            f"n={_edge_score(conn, noble_v1, pid, 'OPINION_OF')}, s={_edge_score(conn, seeker_2, pid, 'OPINION_OF')}",
        )
        conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = ''", {"c": spy_cover})

        # Away lord takes 0 ignore penalty across 3+ days and departure.
        d_away = d_base + 10
        conn.execute(
            "MATCH (g:GameState) SET g.journeys = $j",
            {"j": json.dumps([{"v": 2, "is_player": True, "char_id": pid, "party": {"leader": pid}}])},
        )
        arrivals.save_arrivals_state(conn, lambda s: (s.__setitem__("court_arrivals", {}), s.__setitem__("arrivals_cursor_day", d_away)))
        _set_opinion(conn, noble_v1, pid, 0)
        arrivals.on_visitor_arrival(conn, noble_v1, home_fort, d_away * 1440 + 600, kind="noble")
        arrivals.daily_sweep(conn, d_away + 4)
        arrivals.on_visitor_departure(conn, noble_v1, home_fort, d_away + 4)
        check(
            "A2.15 away lord on journey incurs 0 ignore penalty after 4 days & departure",
            _edge_score(conn, noble_v1, pid, "OPINION_OF") is None,
            str(_edge_score(conn, noble_v1, pid, "OPINION_OF")),
        )
        conn.execute("MATCH (g:GameState) SET g.journeys = '[]'")

        # 7. NPC Parity: player awake in NPC fort's Great Hall hears NPC visitor cried,
        #    with zero player court_arrivals rows created.
        npc_fort, _ = npc_rulers[0]
        _, npc_hall = arrivals.ensure_host_castle_interior(conn, npc_fort)
        _set_located_in(conn, locations, pid, npc_hall)
        arrivals.save_arrivals_state(conn, lambda s: s.__setitem__("court_arrivals", {}))
        cries_before = len(cry_calls)
        arrivals.on_visitor_arrival(conn, noble_v2, npc_fort, (d_away + 5) * 1440 + 600, kind="noble")
        check(
            "A2.16 NPC parity: player awake in NPC Great Hall hears visitor cry with zero player court_arrivals",
            len(cry_calls) == cries_before + 1
            and cry_calls[-1][0] == npc_fort
            and cry_calls[-1][1] == noble_v2
            and (guests.load_state(conn).get("court_arrivals") or {}) == {},
            f"cries={cry_calls[-1:]}, cmap={guests.load_state(conn).get('court_arrivals')}",
        )

        # 7b. Gone visitor (travelling / dead): hidden from Great Hall bar, 409 on receive, closed on sweep.
        d_gone = d_away + 6
        _set_located_in(conn, locations, pid, home_hall)
        arrivals.save_arrivals_state(
            conn,
            lambda s: (s.__setitem__("court_arrivals", {}), s.__setitem__("arrivals_cursor_day", d_gone)),
        )
        arrivals.on_visitor_arrival(conn, seeker_2, home_fort, d_gone * 1440 + 600, kind="seeker")
        aid_gone = f"arr|{seeker_2}|{d_gone}"
        shown_before = any(r["id"] == aid_gone for r in arrivals_api.arrivals_state(room_id=home_hall)["receptions"])
        conn.execute(
            "MATCH (g:GameState) SET g.journeys = $j",
            {"j": json.dumps([{"v": 2, "kind": "npc_return", "char_id": seeker_2, "party": {"leader": seeker_2}}])},
        )
        hidden_on_road = all(r["id"] != aid_gone for r in arrivals_api.arrivals_state(room_id=home_hall)["receptions"])
        rcv_on_road = arrivals.receive_visitor(conn, pid, aid_gone, d_gone * 1440 + 610)
        conn.execute("MATCH (g:GameState) SET g.journeys = '[]'")
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": seeker_2})
        arrivals.daily_sweep(conn, d_gone + 1)
        rec_dead = (guests.load_state(conn).get("court_arrivals") or {}).get(aid_gone) or {}
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": seeker_2})
        check(
            "A2.16b gone visitor (travelling/dead) is omitted from hall bar, 409s receive_visitor, and closes on daily_sweep",
            shown_before
            and hidden_on_road
            and rcv_on_road.get("ok") is False
            and rcv_on_road.get("status") == 409
            and rec_dead.get("state") == "departed"
            and int(rec_dead.get("opinion_delta") or 0) == 0,
            f"shown={shown_before}, hidden={hidden_on_road}, rcv={rcv_on_road}, dead={rec_dead}",
        )

        # 7c. Seekers dealt with by ANY door (herald seat, non-serves_cid==pid attendant role,
        #     refused with guest-right, or settled in town) close court_arrivals with 0 -5 snubs.
        d_doors = d_gone + 4
        c_herald, c_att, c_gr, c_town = commoners[2], commoners[3], commoners[4], commoners[5]
        saved_chars = {}
        for cx in (c_herald, c_att, c_gr, c_town):
            crow = ph.rows(
                conn,
                "MATCH (c:Character {id: $c}) "
                "OPTIONAL MATCH (c)-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN c.roles, coalesce(c.serves_cid, ''), coalesce(c.home_id, ''), coalesce(l.id, '') "
                "ORDER BY l.id LIMIT 1",
                {"c": cx},
            )
            saved_chars[cx] = crow[0] if crow else ([], "", "", "")
            _set_opinion(conn, cx, pid, 0)
        prev_herald = herald.herald_of(conn, pid)
        prev_no_llm = os.environ.get("SOVEREIGN_NO_LLM")
        os.environ["SOVEREIGN_NO_LLM"] = "1"
        try:
            _set_located_in(conn, locations, pid, home_hall)
            arrivals.save_arrivals_state(
                conn,
                lambda s: (s.__setitem__("court_arrivals", {}), s.__setitem__("arrivals_cursor_day", d_doors)),
            )
            home_keep_rows = ph.rows(
                conn,
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
                {"f": home_fort},
            )
            home_keep_id = str(home_keep_rows[0][0]) if home_keep_rows else home_fort
            town_rows = ph.rows(
                conn,
                "MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id LIMIT 1",
            )
            town_id = str(town_rows[0][0]) if town_rows else npc_rulers[0][0]

            conn.execute(
                "MATCH (g:GameState) SET g.noble_visits = $v",
                {
                    "v": json.dumps([
                        {
                            "leader": c_gr,
                            "host": pid,
                            "dest": home_fort,
                            "reason": "seek_service",
                            "arrive_day": d_doors,
                            "depart_day": d_doors + 10,
                        }
                    ])
                },
            )
            for cx in (c_herald, c_att, c_gr, c_town):
                arrivals.on_visitor_arrival(conn, cx, home_fort, d_doors * 1440 + 600, kind="seeker")

            # (a) Seated as Herald (serves_cid == '')
            herald.seat(conn, pid, c_herald)
            # (b) Hired into Keeper of the linen attendant role at home_fort (serves_cid == '')
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.roles = $r, c.serves_cid = '', c.home_id = $h",
                {"c": c_att, "r": ["Resident", "Household", "Keeper of the linen"], "h": home_keep_id},
            )
            # (c) Refused seeker granted 2 nights of guest-right
            fst_d = finance_engine._load_state(conn) or {}
            fst_d.setdefault("seekers", {})[c_gr] = {
                "cid": c_gr,
                "phase": "lodged",
                "host": pid,
                "fort": home_fort,
                "lodged_day": d_doors,
                "lord_told": True,
                "told_day": d_doors,
                "offer_state": "",
            }
            finance_engine._save_state(conn, fst_d)
            ref_res = seekers.refuse_seeker(conn, pid, c_gr, day=d_doors)
            gr_res = seekers.answer_guest_right(conn, pid, c_gr, True, day=d_doors)
            # (d) Turned-out / timed-out seeker who settled in a town
            _set_located_in(conn, locations, c_town, town_id)
            fst_d2 = finance_engine._load_state(conn) or {}
            fst_d2.setdefault("seekers", {})[c_town] = {
                "cid": c_town,
                "phase": "settled",
                "settled": True,
                "town": town_id,
                "end_day": d_doors,
            }
            finance_engine._save_state(conn, fst_d2)

            recs_live = {r["visitor_cid"] for r in arrivals_api.arrivals_state(room_id=home_hall)["receptions"]}
            arrivals.daily_sweep(conn, d_doors + 4)
            cmap_doors = guests.load_state(conn).get("court_arrivals") or {}
            states_doors = {
                cx: (cmap_doors.get(f"arr|{cx}|{d_doors}") or {}).get("state")
                for cx in (c_herald, c_att, c_gr, c_town)
            }
            snubs_doors = {
                cx: _edge_score(conn, cx, pid, "OPINION_OF")
                for cx in (c_herald, c_att, c_gr, c_town)
            }
            check(
                "A2.16c seekers dealt with via herald, attendant role, guest-right, or town settlement close court_arrivals with 0 snubs",
                bool(ref_res.get("ok"))
                and bool(gr_res.get("ok"))
                and recs_live.isdisjoint({c_herald, c_att, c_gr, c_town})
                and states_doors.get(c_herald) == "received"
                and states_doors.get(c_att) == "received"
                and states_doors.get(c_gr) == "received"
                and states_doors.get(c_town) == "departed"
                and all(v is None for v in snubs_doors.values()),
                f"live={recs_live}, states={states_doors}, snubs={snubs_doors}",
            )
        finally:
            if prev_no_llm is None:
                os.environ.pop("SOVEREIGN_NO_LLM", None)
            else:
                os.environ["SOVEREIGN_NO_LLM"] = prev_no_llm
            herald.unseat(conn, pid, c_herald)
            if prev_herald:
                herald.seat(conn, pid, prev_herald)
            for cx, (r_old, s_old, h_old, l_old) in saved_chars.items():
                conn.execute(
                    "MATCH (c:Character {id: $c}) SET c.roles = $r, c.serves_cid = $s, c.home_id = $h",
                    {"c": cx, "r": list(r_old or []), "s": str(s_old or ""), "h": str(h_old or "")},
                )
                if l_old:
                    _set_located_in(conn, locations, cx, str(l_old))
            fst_cln = finance_engine._load_state(conn) or {}
            for cx in (c_gr, c_town):
                (fst_cln.get("seekers") or {}).pop(cx, None)
            finance_engine._save_state(conn, fst_cln)
            conn.execute("MATCH (g:GameState) SET g.noble_visits = '[]'")

        # 7d. receive_visitor while an informal parley is open closes the talk via post_parley_leave
        #     (preserving transcript for leaver summarization & reckoning) and clears session_history.
        d_par = d_doors + 6
        _set_located_in(conn, locations, pid, home_hall)
        arrivals.save_arrivals_state(
            conn,
            lambda s: (s.__setitem__("court_arrivals", {}), s.__setitem__("arrivals_cursor_day", d_par)),
        )
        _set_opinion(conn, noble_v1, pid, 0)
        arrivals.on_visitor_arrival(conn, noble_v1, home_fort, d_par * 1440 + 600, kind="noble")
        aid_par = f"arr|{noble_v1}|{d_par}"

        class _ParleyCloseMainStub:
            def __init__(self):
                self.conn = conn
                self.character_locations = locations
                self.active_parley_members = {pid, commoners[0]}
                self.session_history = [("Lord", '"Prior talk line 1"'), ("Companion", '"Prior talk line 2"')]
                self.last_reckoned_idx = 2
                self.witnessed_history = {commoners[0]: [("Lord", '"Prior talk line 1"')]}
                self.summarized_characters = {commoners[0]}
                self.bed_rolled_with = {commoners[0]}
                self.challenge_rolls = {"prior": 1}
                self.leave_snapshots = []

            def _clear_parley_state(self):
                self.active_parley_members.clear()

            def post_parley_leave(self):
                self.leave_snapshots.append((
                    set(self.active_parley_members),
                    list(self.session_history),
                    int(self.last_reckoned_idx),
                ))
                conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
                self._clear_parley_state()

            def _admit_to_parley(self, c, why=None):
                self.active_parley_members.add(c)

            def _file_entry_lines(self, pairs, members):
                for pr in pairs:
                    self.session_history.append(pr)
                    for m_obj in members:
                        mid_c = m_obj["id"] if isinstance(m_obj, dict) else str(m_obj)
                        self.witnessed_history.setdefault(mid_c, []).append(pr)

        pm_stub = _ParleyCloseMainStub()
        mainref.live_main = lambda: pm_stub
        rcv_mid = arrivals.receive_visitor(conn, pid, aid_par, d_par * 1440 + 610)
        mainref.live_main = orig_live_main
        mode_rows = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_mode")
        cur_mode = str(mode_rows[0][0] or "") if mode_rows else ""
        check(
            "A2.16d receive_visitor closes open informal parley via post_parley_leave and resets session_history/watermark",
            rcv_mid.get("ok") is True
            and len(pm_stub.leave_snapshots) == 1
            and pm_stub.leave_snapshots[0][0] == {pid, commoners[0]}
            and len(pm_stub.leave_snapshots[0][1]) == 2
            and pm_stub.leave_snapshots[0][2] == 2
            and pm_stub.last_reckoned_idx == 0
            and len(pm_stub.session_history) == 1
            and "Prior talk" not in json.dumps(pm_stub.session_history)
            and commoners[0] not in pm_stub.witnessed_history
            and noble_v1 in pm_stub.witnessed_history
            and pm_stub.summarized_characters == set()
            and pm_stub.bed_rolled_with == set()
            and pm_stub.challenge_rolls == {}
            and pm_stub.active_parley_members == {pid, noble_v1}
            and cur_mode == "parley",
            f"rcv={rcv_mid}, snaps={pm_stub.leave_snapshots}, hist={pm_stub.session_history}, mode={cur_mode}",
        )
    finally:
        mainref.live_main = orig_live_main
        if orig_cry is not None:
            herald.cry_arrival = orig_cry
        else:
            delattr(herald, "cry_arrival")

    # 8. 7-Day Catch-Up Equivalence on two identical pristine world copies.
    db_a = conn_a = db_b = conn_b = None
    try:
        db_a, conn_a = ph.open_world(ph.fresh_world(work_dir, src_db, "catchup_step"))
        db_b, conn_b = ph.open_world(ph.fresh_world(work_dir, src_db, "catchup_jump"))
        ph.wire(conn_a)
        ph.wire(conn_b)
        d0 = int(guests._today_ord(conn_a))
        t0 = d0 * 1440 + 600

        for c_ in (conn_a, conn_b):
            arrivals.ensure_host_castle_interior(c_, home_fort)
            _set_opinion(c_, noble_v1, pid, 0)
            _set_opinion(c_, seeker_1, pid, 0)
            arrivals.on_visitor_arrival(c_, noble_v1, home_fort, t0, kind="noble")
            arrivals.on_visitor_arrival(c_, seeker_1, home_fort, t0, kind="seeker")

        for k in range(1, 8):
            arrivals.daily_sweep(conn_a, d0 + k)
        arrivals.daily_sweep(conn_b, d0 + 7)

        st_a = guests.load_state(conn_a)
        st_b = guests.load_state(conn_b)
        op_a = (_edge_score(conn_a, noble_v1, pid, "OPINION_OF"), _edge_score(conn_a, seeker_1, pid, "OPINION_OF"))
        op_b = (_edge_score(conn_b, noble_v1, pid, "OPINION_OF"), _edge_score(conn_b, seeker_1, pid, "OPINION_OF"))
        check(
            "A2.17 7-day catch-up equivalence: 7 x daily_sweep(d) == 1 x daily_sweep(d0 + 7)",
            st_a.get("court_arrivals") == st_b.get("court_arrivals")
            and st_a.get("arrivals_cursor_day") == st_b.get("arrivals_cursor_day") == d0 + 7
            and op_a == op_b == (-5, -5),
            f"op_a={op_a}, op_b={op_b}, cur=({st_a.get('arrivals_cursor_day')},{st_b.get('arrivals_cursor_day')})",
        )
    finally:
        if db_a is not None:
            ph.close_world(db_a, conn_a)
        if db_b is not None:
            ph.close_world(db_b, conn_b)


def run_pulse_hook_probe(conn, pid):
    """P. The idle pulse's one call (arrivals.pulse_hook): it pumps the hall
    ONLY when a visit or an uncried court arrival is pending - a quiet castle
    pays one GameState read - and its signature moves exactly when what the
    hall's reception would show moves (pending / cried / settled)."""
    from db import arrivals, guests

    saved = guests.load_state(conn)
    calls = []
    real_pump = arrivals.pump_visit
    arrivals.pump_visit = lambda c, p, n: calls.append(n) or {}
    try:
        def _stage(pv, cmap):
            def _m(s):
                s["player_visit"] = pv
                s["court_arrivals"] = cmap
            arrivals.save_arrivals_state(conn, _m)

        _stage(None, {})
        sig0 = arrivals.pulse_hook(conn, pid, 1000)
        check("P.1 quiet castle: no pump, empty signature", not calls and sig0 == "",
              f"calls={calls} sig={sig0!r}")

        _stage(None, {"arr|x|1": {"id": "arr|x|1", "state": "pending", "cried_in_hall": False}})
        sig1 = arrivals.pulse_hook(conn, pid, 1001)
        check("P.2 an uncried pending arrival pumps the hall", calls == [1001], f"calls={calls}")
        check("P.3 signature names it uncried", sig1 == "arr|x|1:0", repr(sig1))

        calls.clear()
        _stage(None, {"arr|x|1": {"id": "arr|x|1", "state": "pending", "cried_in_hall": True}})
        sig2 = arrivals.pulse_hook(conn, pid, 1002)
        check("P.4 once cried: no pump, signature moved", not calls and sig2 == "arr|x|1:1" and sig2 != sig1,
              f"calls={calls} sig={sig2!r}")

        _stage(None, {"arr|x|1": {"id": "arr|x|1", "state": "received", "cried_in_hall": True}})
        sig3 = arrivals.pulse_hook(conn, pid, 1003)
        check("P.5 settled: signature empties", not calls and sig3 == "", repr(sig3))

        _stage({"fort_id": "f_x", "hall_cried": True, "host_decision": "keep_waiting"}, {})
        sig4 = arrivals.pulse_hook(conn, pid, 1004)
        check("P.6 a visit under way pumps (keep_waiting re-look, departure)", calls == [1004]
              and "keep_waiting" in sig4, f"calls={calls} sig={sig4!r}")
        check("P.7 pulse_hook with no player is inert", arrivals.pulse_hook(conn, "", 1005) == "")
    finally:
        arrivals.pump_visit = real_pump

        def _restore(s):
            s["player_visit"] = saved.get("player_visit")
            s["court_arrivals"] = saved.get("court_arrivals") or {}
        arrivals.save_arrivals_state(conn, _restore)


def main():
    work = tempfile.mkdtemp(
        prefix="arrivals_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "arrivals_probe"))
            ph.assert_single_identity()
            locations = ph.wire(conn)
            from db import noble_travel
            from db.travel_routing import RouteEngine

            engine = RouteEngine(conn)
            noble_travel.configure(conn, engine)

            pid, home_fort = ph.world_ids(conn)
            npc_rulers, commoners = _discover_cast(conn, pid, home_fort)
            check(
                "cast discovered dynamically on world copy",
                bool(pid and home_fort and len(npc_rulers) >= 2 and len(commoners) >= 10),
                f"pid={pid}, home={home_fort}, rulers={len(npc_rulers)}, commoners={len(commoners)}",
            )
            if pid and home_fort and len(npc_rulers) >= 2 and len(commoners) >= 10:
                run_a1_probe(conn, locations, pid, home_fort, npc_rulers, commoners)
                run_a2_probe(conn, locations, pid, home_fort, npc_rulers, commoners, work, src)
            if pid:
                run_pulse_hook_probe(conn, pid)
            ph.assert_single_identity()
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


if __name__ == "__main__":
    sys.exit(main())
