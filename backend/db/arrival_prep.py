"""Road-ahead key-cast enrichment for foreign castle arrivals (Arrivals Part E).

While the player rides the final day toward an NPC Fortification, the idle
engine is quiet and the single background model lane (`tick_engine.queue_background`)
is free. This module staffs any unvisited destination keep's key offices
(including seating an NPC court's missing herald, never the player's) and drips
thin (`is_placeholder = true`) key souls one at a time through
`main.generate_placeholder_character_on_demand` so the gate greeter, herald/crier,
host ruler, family, and sworn council have full sheets when the party rides in.

Invariants:
  - Zero synchronous LLM calls on `/api/tick`, `/api/travel/*`, `/api/room`, or
    `_player_arrival`; zero new prompts and zero canned voice.
  - Yields to `parley_session.defer_while_parley` whenever the player is in a
    live parley (road-column talk, camp talk, or toll-bar parley).
  - Re-checks `_still_bound_for(conn, fort_id)` before every background job and
    chain step so route diversions (`plan_amend`) or cancellations abort cleanly.
  - Never enriches on homecoming / player-held forts and never auto-seats a
    herald for the player.
"""
import contextlib
import json
import os
import sys
import threading

import world_manager

LAST_DAY_RIDING_MIN = 480   # travel_model.RIDING_MINUTES_PER_DAY fallback
LAST_DAY_V1_MIN = 1440      # legacy v1 remaining-minutes threshold
MAX_AHEAD_CAST = 9          # 5 core welcome roles + up to 4 sworn council seats
ENRICH_OVERRIDE = None      # probe-only seam: callable(conn, cid) -> Any

_COUNCIL_PRIO = ("Chancellor", "Marshal", "Spymaster", "Captain of the Guard")
_SERVANT_STANDIN_ORDER = {
    "butler": 0,
    "hall_servant": 1,
    "porter": 2,
    "courtier": 3,
}

_LOCK = threading.RLock()
_STATE = {
    "trip_key": "",          # f"{pid}|{trip_id or 'road'}|{fort_id}"
    "fort_id": "",           # target Fortification id currently being warmed
    "queue": [],             # ordered list[str] of remaining thin cids
    "queued_ever": set(),    # cids already queued for this trip_key (dedupe across strides)
    "inflight_cid": "",      # cid currently running on queue_background (or "")
    "worker_active": False,  # True while _arrival_prep_job owns queue_background
}


def _rows(conn, query, params=None):
    if conn is None:
        return []
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _living_player_id(conn) -> str | None:
    row = _one(
        conn,
        "MATCH (c:Character) WHERE $role IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 1",
        {"role": "Player"},
    )
    return row[0] if row else None


def _journey_leader(journey: dict) -> str:
    if not isinstance(journey, dict):
        return ""
    party = journey.get("party")
    if isinstance(party, dict) and party.get("leader"):
        return str(party["leader"])
    return str(journey.get("leader_cid") or journey.get("char_id") or "")


def _ensure_enrich_schemas(conn) -> None:
    """Pre-ensure lazy DDL used by `_ondemand_context` and `memory_gen.write_parsed`
    so background enrichment never triggers DDL mid-drip (Kuzu Law 4)."""
    if conn is None:
        return
    try:
        from db import deeds
        deeds.ensure_schema(conn)
    except Exception as exc:
        print(f"[arrival_prep] deeds schema pre-check skipped: {exc}")
    try:
        from db import edge_memory_engine
        edge_memory_engine.ensure_memory_node_narrative_column(conn)
    except Exception as exc:
        print(f"[arrival_prep] memory narrative pre-check skipped: {exc}")


@contextlib.contextmanager
def _kuzu_section(label: str, fallback=None):
    """House Kuzu guard for background enrichment steps (never held across LLM):
    serializes against road-tick / daily-pass transactions (`tick_engine.kuzu_guard`),
    holds off save/fold reopen (`world_manager.writing`), and takes `kuzu_stmt_cache`'s
    per-connection lock around the live handle."""
    import kuzu_stmt_cache
    import tick_engine
    with tick_engine.kuzu_guard():
        with world_manager.writing(label) as ok:
            if not ok or world_manager.maintenance.is_set():
                yield None
                return
            live = world_manager.live_conn(fallback)
            if live is None:
                yield None
                return
            with kuzu_stmt_cache._cache_of(live).lock:
                yield live


def _can_enrich() -> bool:
    if ENRICH_OVERRIDE is not None:
        return True
    if os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return False
    return True


def is_last_day(journey: dict) -> bool:
    if not isinstance(journey, dict) or not journey.get("is_player") or journey.get("dissolved"):
        return False
    if journey.get("v") == 2:
        legs = journey.get("itinerary") or []
        if legs:
            return int(journey.get("leg_index", 0) or 0) >= len(legs) - 1
        rem = float(journey.get("minutes_total", 0) or 0) - float(journey.get("minutes_done", 0) or 0)
        return rem <= float(LAST_DAY_RIDING_MIN)
    rem = float(journey.get("minutes_total", 0) or 0) - float(journey.get("minutes_done", 0) or 0)
    return rem <= float(LAST_DAY_V1_MIN)


def dest_fort_of(conn, journey: dict) -> str | None:
    if conn is None or not isinstance(journey, dict):
        return None
    if not journey.get("is_player") or journey.get("dissolved"):
        return None
    to_id = journey.get("to") or ""
    if not to_id:
        return None
    pid = _living_player_id(conn)
    if not pid:
        return None
    leader = _journey_leader(journey)
    if leader and leader != pid:
        return None
    from db import household_roles, knights
    fort_id = knights.fort_of_node(conn, to_id)
    if not fort_id:
        return None
    try:
        import move_engine
        if getattr(move_engine, "_conn", None) is not None:
            if fort_id == move_engine._home_fort(pid):
                return None
    except Exception:
        pass
    try:
        if knights.is_player_fort(conn, fort_id):
            return None
    except Exception:
        pass
    host_cid = household_roles.lord_of_keep(conn, fort_id)
    if host_cid == pid:
        return None
    return fort_id


def _ensure_cast_minted(conn, fort_id: str, host_cid: str | None, pid: str | None) -> None:
    if conn is None or not fort_id:
        return
    try:
        from db import household_generator, word
        if word.steward_of(conn, fort_id) is None:
            wapi = sys.modules.get("world_api")
            gen_lock = getattr(wapi, "_generation_lock", None) if wapi is not None else None
            if gen_lock is not None:
                with gen_lock:
                    if word.steward_of(conn, fort_id) is None:
                        household_generator.ensure_castle_household(conn, fort_id)
            else:
                household_generator.ensure_castle_household(conn, fort_id)
    except Exception as exc:
        print(f"[arrival_prep] ensure_castle_household for {fort_id} skipped: {exc}")

    if host_cid and host_cid != pid:
        try:
            from db import council_engine
            council_engine.ensure_council(conn, host_cid)
        except Exception as exc:
            print(f"[arrival_prep] ensure_council for {host_cid} skipped: {exc}")
        try:
            from db import herald
            if herald.herald_of(conn, host_cid) is None:
                cands = herald.candidates(conn, host_cid, strict=True)
                if cands:
                    pick_cid = next(
                        (c["cid"] for c in cands if herald._free(conn, c["cid"])[0]),
                        cands[0]["cid"],
                    )
                    herald.seat(conn, host_cid, pick_cid)
        except Exception as exc:
            print(f"[arrival_prep] herald seat for {host_cid} skipped: {exc}")


def _stand_in_crier(conn, fort_id: str, res_ids: set[str], cmap: dict) -> str | None:
    if not res_ids:
        return None
    from db import ages, household_roles, word
    from db.household_generator import role_key_of

    today = household_roles._game_date(conn)
    try:
        from db import dungeon
        held = set(dungeon.prisoner_cids(conn, res_ids))
    except Exception:
        held = set()

    eligible = []
    for cid in sorted(res_ids):
        if cid in held:
            continue
        ch = cmap.get(cid)
        if not ch or ch.get("dead"):
            continue
        roles = ch.get("roles") or []
        if "Player" in roles:
            continue
        age = household_roles._age_on(ch.get("dob"), today)
        if ages.is_infant(age):
            continue
        eligible.append((cid, roles, age))

    if not eligible:
        return None
    elig_set = {cid for cid, _r, _a in eligible}

    # 1. Steward
    stew = word.steward_of(conn, fort_id)
    if stew and stew in elig_set:
        return stew
    for cid, roles, _age in eligible:
        if "Steward" in roles or role_key_of(roles) == "steward":
            return cid

    # 2. Chamberlain / Seneschal
    for cid, roles, _age in eligible:
        if ("Chamberlain" in roles or "Seneschal" in roles
                or role_key_of(roles) in ("chamberlain", "seneschal")):
            return cid

    # 3. Page / Handmaid / Usher
    for cid, roles, _age in eligible:
        if ("Page" in roles or "Handmaid" in roles or "Usher" in roles
                or role_key_of(roles) in ("page", "handmaid")):
            return cid

    # 4. Senior grown household servant on duty
    grown_servants = []
    for cid, roles, age in eligible:
        if ages.is_minor(age):
            continue
        rkey = role_key_of(roles)
        if rkey in _SERVANT_STANDIN_ORDER:
            grown_servants.append((_SERVANT_STANDIN_ORDER[rkey], cid))
    if grown_servants:
        grown_servants.sort()
        return grown_servants[0][1]
    return None


def select_key_cast(conn, fort_id: str) -> list[str]:
    if conn is None or not fort_id:
        return []
    from db import ages, household_roles, knights, word

    pid = _living_player_id(conn)
    if not pid:
        return []
    try:
        if knights.is_player_fort(conn, fort_id):
            return []
    except Exception:
        pass
    host_cid = household_roles.lord_of_keep(conn, fort_id)
    if host_cid == pid:
        return []

    _ensure_cast_minted(conn, fort_id, host_cid, pid)
    if not host_cid:
        host_cid = household_roles.lord_of_keep(conn, fort_id)
        if pid and host_cid == pid:
            return []

    res_ids = household_roles._fort_resident_ids(conn, fort_id)
    cmap = household_roles._char_map(conn, res_ids | ({host_cid} if host_cid else set()))
    today = household_roles._game_date(conn)

    ordered = []
    seen = set()

    def _add(cid):
        if cid and cid not in seen:
            seen.add(cid)
            ordered.append(cid)

    # Slot 0: Host ruler (plus resident keeper when host seats elsewhere)
    if host_cid:
        _add(host_cid)
    if not host_cid or host_cid not in res_ids:
        try:
            from db import finance_engine
            cast_raw = (finance_engine._load_state(conn).get("castellans") or {}).get(fort_id)
            cast_cid = cast_raw.get("cid") if isinstance(cast_raw, dict) else cast_raw
            if isinstance(cast_cid, str) and cast_cid in res_ids:
                _add(cast_cid)
        except Exception:
            pass
        try:
            from db import titles
            county_tid = None
            for q_ct in (
                "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(cap:LocationNode)"
                "-[:CONTAINS]->(:LocationNode {id: $fid}) "
                "RETURN t.id ORDER BY CASE WHEN t.tier = 'Count' THEN 0 ELSE 1 END, t.id LIMIT 1",
                "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(:LocationNode {id: $fid}) "
                "RETURN t.id ORDER BY CASE WHEN t.tier = 'Count' THEN 0 ELSE 1 END, t.id LIMIT 1",
            ):
                trow = _one(conn, q_ct, {"fid": fort_id})
                if trow and trow[0]:
                    county_tid = trow[0]
                    break
            if county_tid:
                gov_cid = titles.governor_of(conn, county_tid)
                if gov_cid and gov_cid in res_ids:
                    _add(gov_cid)
        except Exception:
            pass

    # Slot 1: Herald (plus stand-in crier when herald is absent or riding)
    hid = None
    need_standin = True
    if host_cid:
        try:
            from db import herald
            hid = herald.herald_of(conn, host_cid)
            if hid and hid in res_ids:
                _add(hid)
                need_standin = (
                    hid in herald.riding_cids(conn)
                    or not herald._free(conn, hid)[0]
                )
        except Exception:
            need_standin = True
    if need_standin:
        _add(_stand_in_crier(conn, fort_id, res_ids, cmap))

    # Slot 2: Steward
    stew = word.steward_of(conn, fort_id)
    if stew:
        _add(stew)
    if host_cid:
        for cid in sorted(res_ids):
            ch = cmap.get(cid)
            if ch and ch.get("council_of") == host_cid and "Steward" in (ch.get("roles") or []):
                _add(cid)

    # Slot 3: Spouse(s) of host_cid (resident spouses first)
    if host_cid:
        try:
            spouses = household_roles._spouses_of(conn, host_cid)
            for sp_cid in sorted(spouses, key=lambda c: (0 if c in res_ids else 1, c)):
                _add(sp_cid)
        except Exception:
            pass

    # Slot 4: Heir of host_cid (first living non-infant heir, preferring resident)
    if host_cid:
        try:
            from db import death_engine
            top_tid = knights.top_title_of(conn, host_cid)
            law = "male_preference_primogeniture"
            if top_tid:
                lrow = _one(
                    conn,
                    "MATCH (t:TitleNode {id: $t}) RETURN t.succession_law",
                    {"t": top_tid},
                )
                if lrow and lrow[0]:
                    law = lrow[0]
            heirs = death_engine.line_of_succession(conn, host_cid, law, cap=3)
            if heirs:
                hmap = household_roles._char_map(conn, heirs)
                valid_heirs = []
                for hcid in heirs:
                    hch = hmap.get(hcid)
                    if not hch or hch.get("dead") or "Player" in (hch.get("roles") or []):
                        continue
                    hage = household_roles._age_on(hch.get("dob"), today)
                    if ages.is_infant(hage):
                        continue
                    valid_heirs.append(hcid)
                if valid_heirs:
                    chosen_heir = next((h for h in valid_heirs if h in res_ids), valid_heirs[0])
                    _add(chosen_heir)
        except Exception:
            pass

    # Slot 5: Resident sworn council officers of host_cid
    if host_cid:
        def _council_rank(roles):
            rset = set(roles or [])
            for idx, title in enumerate(_COUNCIL_PRIO):
                if title in rset:
                    return idx
            return len(_COUNCIL_PRIO)

        crows = _rows(
            conn,
            "MATCH (c:Character) "
            "WHERE coalesce(c.council_of, '') = $h "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles ORDER BY c.id",
            {"h": host_cid},
        )
        resident_council = [
            (_council_rank(roles), cid)
            for cid, roles in crows
            if cid in res_ids
        ]
        resident_council.sort()
        for _rk, cid in resident_council:
            _add(cid)

    if not ordered:
        return []

    # Batched filter to thin, living, non-player, non-infant souls
    meta = {}
    for cid, is_ph, is_dead, roles, dob in _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids "
        "RETURN c.id, coalesce(c.is_placeholder, false), "
        "coalesce(c.is_dead, false), c.roles, c.dob ORDER BY c.id",
        {"ids": sorted(seen)},
    ):
        meta[cid] = (bool(is_ph), bool(is_dead), list(roles or []), dob)

    filtered = []
    for cid in ordered:
        rec = meta.get(cid)
        if not rec:
            continue
        is_ph, is_dead, roles, dob = rec
        if not is_ph or is_dead or "Player" in roles:
            continue
        if ages.is_infant(household_roles._age_on(dob, today)):
            continue
        filtered.append(cid)
        if len(filtered) >= MAX_AHEAD_CAST:
            break
    return filtered


def _load_journeys_for(conn) -> list:
    row = _one(
        conn,
        "MATCH (g:GameState) WHERE g.id <> $skip RETURN g.journeys ORDER BY g.id LIMIT 1",
        {"skip": ""},
    )
    if not row or not row[0]:
        return []
    try:
        return json.loads(row[0]) or []
    except (TypeError, ValueError):
        return []


def _still_bound_for(conn, fort_id: str) -> bool:
    if conn is None or not fort_id:
        return False
    pid = _living_player_id(conn)
    if not pid:
        return False
    with _LOCK:
        trip_key = _STATE["trip_key"]
    if trip_key and not trip_key.startswith(f"{pid}|"):
        return False
    journeys = _load_journeys_for(conn)
    pj = next(
        (x for x in journeys
         if isinstance(x, dict) and x.get("is_player") and not x.get("dissolved")),
        None,
    )
    if pj is not None:
        leader = _journey_leader(pj)
        if leader and leader != pid:
            return False
        return dest_fort_of(conn, pj) == fort_id and is_last_day(pj)

    # Player is no longer on the road: true iff this living traveller arrived at fort_id.
    if not trip_key or not trip_key.startswith(f"{pid}|"):
        return False
    from db import household_roles, knights
    try:
        if knights.is_player_fort(conn, fort_id):
            return False
    except Exception:
        pass
    if household_roles.lord_of_keep(conn, fort_id) == pid:
        return False
    cur = None
    try:
        import tick_engine
        if tick_engine._get_locations is not None:
            cur = (tick_engine._get_locations() or {}).get(pid)
    except Exception:
        cur = None
    if not cur:
        lrow = _one(
            conn,
            "MATCH (:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"p": pid},
        )
        cur = lrow[0] if lrow else None
    return bool(cur and knights.fort_of_node(conn, cur) == fort_id)


def cancel_ahead(reason: str = "") -> None:
    with _LOCK:
        was_fort = _STATE["fort_id"]
        had_q = len(_STATE["queue"])
        _STATE["trip_key"] = ""
        _STATE["fort_id"] = ""
        _STATE["queue"].clear()
        _STATE["queued_ever"].clear()
    if was_fort and had_q and reason:
        print(f"[arrival_prep] cancelled {had_q} queued soul(s) for {was_fort} ({reason})")


def _enrich_one(conn, fort_id: str, cid: str) -> bool:
    if not cid:
        return False
    override = ENRICH_OVERRIDE
    if override is not None:
        with _kuzu_section("arrival_prep_ctx", conn) as live:
            if live is None:
                return False
            if not _still_bound_for(live, fort_id):
                cancel_ahead("no_longer_bound")
                return False
            crow = _one(
                live,
                "MATCH (c:Character {id: $c}) "
                "RETURN coalesce(c.is_placeholder, false), coalesce(c.is_dead, false)",
                {"c": cid},
            )
            if not (crow and crow[0] and not crow[1]):
                return False
            override(live, cid)
        return True

    if os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return False
    import mainref
    if not mainref.wait_main_ready(30.0):
        return False
    m = mainref.live_main()
    if m is None or not hasattr(m, "generate_placeholder_character_on_demand"):
        return False

    gen_fn = m.generate_placeholder_character_on_demand
    can_split = (
        getattr(gen_fn, "__name__", "") == "generate_placeholder_character_on_demand"
        and getattr(gen_fn, "__module__", "") == getattr(m, "__name__", "")
        and hasattr(m, "_ondemand_context")
        and hasattr(m, "_ondemand_write")
    )
    if not can_split:
        with _kuzu_section("enrich-write", conn) as live:
            if live is None:
                return False
            if not _still_bound_for(live, fort_id):
                cancel_ahead("no_longer_bound")
                return False
            crow = _one(
                live,
                "MATCH (c:Character {id: $c}) "
                "RETURN coalesce(c.is_placeholder, false), coalesce(c.is_dead, false)",
                {"c": cid},
            )
            if not (crow and crow[0] and not crow[1]):
                return False
            _ensure_enrich_schemas(live)
            gen_fn(live, cid)
        return True

    # Phase 1: snapshot graph context under Kuzu + write guard (short, no LLM).
    ctx = None
    with _kuzu_section("arrival_prep_ctx", conn) as live:
        if live is None:
            return False
        if not _still_bound_for(live, fort_id):
            cancel_ahead("no_longer_bound")
            return False
        crow = _one(
            live,
            "MATCH (c:Character {id: $c}) "
            "RETURN coalesce(c.is_placeholder, false), coalesce(c.is_dead, false)",
            {"c": cid},
        )
        if not (crow and crow[0] and not crow[1]):
            return False
        _ensure_enrich_schemas(live)
        ctx = m._ondemand_context(live, cid)
    if ctx is None or world_manager.maintenance.is_set():
        return False

    # Phase 2: whole-soul LLM completion completely outside Kuzu/write locks.
    from db import whole_soul as _ws_lazy
    _rules = (m._child_field_rules(ctx["station"]) if ctx["is_child"]
              else m._adult_field_rules(ctx["station"]))
    system_prompt = _ws_lazy.whole_soul_system(
        _rules, is_child=ctx["is_child"], year=ctx["game_date"].year)
    try:
        m.ensure_llm_up(60)
        response = m.ai_client.chat.completions.create(
            model="default",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": _ws_lazy.whole_soul_user(
                    ctx["profile"], m._lazy_soul_ctx(ctx))},
            ],
            response_format={"type": "json_object"},
            temperature=0.8,
            max_tokens=4096,
            timeout=90.0,
            extra_body={"thinking_budget_tokens": 0},
        )
        _whole = m._ondemand_json(response.choices[0].message, ctx["name"])
        _memories = _whole.pop("long_term_memories", None)
        if _whole.get("voice"):
            _whole["voice_profile"] = _whole["voice"]
        enriched = m._ondemand_clean(_whole)
    except Exception as exc:
        print(f"AI enrichment failed for {ctx['name']} on-demand: {exc}. "
              f"Left thin — the next contact will try again.")
        raise

    # Phase 3: persist enriched sheet, soul, and memories under Kuzu + write guard.
    with _kuzu_section("enrich-write", conn) as live:
        if live is None:
            return False
        if not _still_bound_for(live, fort_id):
            cancel_ahead("no_longer_bound")
            return False
        crow2 = _one(
            live,
            "MATCH (c:Character {id: $c}) "
            "RETURN coalesce(c.is_placeholder, false), coalesce(c.is_dead, false)",
            {"c": cid},
        )
        if not (crow2 and crow2[0] and not crow2[1]):
            return False
        _ensure_enrich_schemas(live)
        m._ondemand_write(live, ctx, enriched)
        try:
            from db import soul as _soul_stamp
            _sheet = _soul_stamp.clean_soul_shape(
                enriched,
                list(ctx["mock"].visible_traits or []),
                list(ctx["mock"].values or []),
                (ctx["profile"] or {}).get("gender") or "Male",
            )
            live.execute(
                "MATCH (c:Character {id: $id}) SET c.soul = $s",
                {"id": cid, "s": json.dumps(_sheet)},
            )
        except Exception as _sh_exc:
            print(f"[soul] on-demand sheet write skipped for {ctx['name']}: {_sh_exc}")
        try:
            if _memories:
                from db import memory_gen as _mg_ondemand
                n = _mg_ondemand.write_parsed(
                    live, cid, {"long_term_memories": list(_memories)},
                    ctx.get("memory_dates"), game_date=ctx["game_date"],
                )
                print(f"[memory_gen] {ctx['name']}: {n} memories written with the sheet")
        except Exception as _mq_exc:
            print(f"[memory_gen] writing memories for {cid} skipped: {_mq_exc}")
    return True


def _park_for_parley(fort_id: str) -> bool:
    if not fort_id:
        return False
    try:
        import parley_session as _ps

        def _deferred_starter():
            with _LOCK:
                if not _STATE["queue"] or _STATE["fort_id"] != fort_id:
                    return True
                if _STATE["worker_active"] or _STATE["inflight_cid"]:
                    return True
            if _kick(None):
                return True
            with _LOCK:
                if not _STATE["queue"] or _STATE["fort_id"] != fort_id:
                    return True
            return _ps.RETRY_LATER

        return bool(_ps.defer_while_parley(
            _deferred_starter,
            label=f"arrival_prep {fort_id}",
            key=f"arrival_prep:{fort_id}",
        ))
    except Exception as exc:
        print(f"[arrival_prep] parley defer check skipped: {exc}")
        return False


def _kick(conn=None) -> bool:
    if (
        not _can_enrich()
        or world_manager.maintenance.is_set()
        or getattr(world_manager, "_bg_gate", [None])[0] == "stop"
    ):
        return False
    with _LOCK:
        if _STATE["worker_active"] or _STATE["inflight_cid"] or not _STATE["queue"]:
            return False
        fort_id = _STATE["fort_id"]
    if not fort_id:
        return False
    if _park_for_parley(fort_id):
        return True

    from db import idle_engine

    with _LOCK:
        if (
            _STATE["worker_active"]
            or _STATE["inflight_cid"]
            or not _STATE["queue"]
            or _STATE["fort_id"] != fort_id
        ):
            return False
        _STATE["worker_active"] = True

    def _arrival_prep_job(_evs):
        try:
            while (
                _can_enrich()
                and not world_manager.maintenance.is_set()
                and getattr(world_manager, "_bg_gate", [None])[0] != "stop"
            ):
                with _LOCK:
                    cur_fort = _STATE["fort_id"]
                    has_q = bool(_STATE["queue"])
                if not has_q or not cur_fort:
                    break
                if _park_for_parley(cur_fort):
                    return
                try:
                    import parley_session as _ps_m
                    if _ps_m.multi_live():
                        return
                except Exception:
                    pass
                cid = ""
                with _LOCK:
                    if _STATE["fort_id"] != cur_fort:
                        continue
                    while _STATE["queue"]:
                        cand = _STATE["queue"].pop(0)
                        if cand not in idle_engine._ENRICH_INFLIGHT:
                            cid = cand
                            break
                    if not cid:
                        break
                    _STATE["inflight_cid"] = cid
                    idle_engine._ENRICH_INFLIGHT.add(cid)
                try:
                    _enrich_one(conn, cur_fort, cid)
                except Exception as exc:
                    print(f"[arrival_prep] enrich {cid} ({cur_fort}) skipped: {exc}")
                finally:
                    with _LOCK:
                        idle_engine._ENRICH_INFLIGHT.discard(cid)
                        if _STATE["inflight_cid"] == cid:
                            _STATE["inflight_cid"] = ""
        finally:
            with _LOCK:
                _STATE["worker_active"] = False

    import tick_engine
    if tick_engine.queue_background(_arrival_prep_job, llm=True):
        return True
    with _LOCK:
        _STATE["worker_active"] = False
    return False


def on_slot_free() -> None:
    """Called when `tick_engine.queue_background` releases `_ambient_busy` so any
    queued arrival_prep work starts immediately without a raw threading.Timer."""
    import tick_engine
    if (
        not _can_enrich()
        or world_manager.maintenance.is_set()
        or getattr(world_manager, "_bg_gate", [None])[0] == "stop"
    ):
        with _LOCK:
            if not _STATE["inflight_cid"] and not getattr(tick_engine, "_ambient_busy", False):
                _STATE["worker_active"] = False
        return
    should_kick = False
    with _LOCK:
        if not _STATE["inflight_cid"] and not getattr(tick_engine, "_ambient_busy", False):
            _STATE["worker_active"] = False
        should_kick = bool(
            _STATE["queue"]
            and _STATE["fort_id"]
            and not _STATE["worker_active"]
            and not _STATE["inflight_cid"]
        )
    if should_kick:
        _kick(None)


def enrich_ahead(conn, journey: dict) -> list[str]:
    conn = world_manager.live_conn(conn)
    if conn is None:
        return []
    import tick_engine
    with tick_engine.kuzu_guard():
        pid = _living_player_id(conn)
        if not pid:
            if isinstance(journey, dict) and journey.get("is_player"):
                cancel_ahead("no_living_player")
            return []
        fort_id = dest_fort_of(conn, journey)
        last_day = is_last_day(journey)
        if not fort_id or not last_day:
            if isinstance(journey, dict) and journey.get("is_player"):
                with _LOCK:
                    cur_fort = _STATE["fort_id"]
                if cur_fort and (not fort_id or cur_fort != fort_id or not last_day):
                    cancel_ahead("diverted_or_not_last_day")
            return []

        if not _can_enrich():
            return []

        _ensure_enrich_schemas(conn)
        trip_key = f"{pid}|{journey.get('trip_id') or 'road'}|{fort_id}"
        cands = select_key_cast(conn, fort_id)

    from db import idle_engine
    has_work = False
    with _LOCK:
        if _STATE["trip_key"] != trip_key:
            _STATE["trip_key"] = trip_key
            _STATE["fort_id"] = fort_id
            _STATE["queue"] = []
            _STATE["queued_ever"] = set()
        added = [
            c for c in cands
            if c not in _STATE["queued_ever"] and c not in idle_engine._ENRICH_INFLIGHT
        ]
        if added:
            _STATE["queue"].extend(added)
            _STATE["queued_ever"].update(added)
        has_work = bool(_STATE["queue"])

    if has_work:
        _kick(conn)
    return added


def wait_inflight(timeout: float = 5.0) -> bool:
    """Wait until no arrival_prep background job is running."""
    import time
    import tick_engine
    deadline = time.monotonic() + max(0.0, float(timeout))
    while time.monotonic() < deadline:
        amb = bool(getattr(tick_engine, "_ambient_busy", False))
        with _LOCK:
            busy = bool(_STATE["inflight_cid"]) or (bool(_STATE["worker_active"]) and amb)
        if not busy and not amb:
            return True
        time.sleep(0.005)
    with _LOCK:
        return not _STATE["inflight_cid"]


def wait_drain(timeout: float = 10.0) -> bool:
    """Wait until the entire arrival_prep queue and inflight job have drained."""
    import time
    import tick_engine
    deadline = time.monotonic() + max(0.0, float(timeout))
    while time.monotonic() < deadline:
        amb = bool(getattr(tick_engine, "_ambient_busy", False))
        with _LOCK:
            busy = (
                bool(_STATE["queue"])
                or bool(_STATE["inflight_cid"])
                or (bool(_STATE["worker_active"]) and amb)
            )
        if not busy and not amb:
            return True
        time.sleep(0.005)
    with _LOCK:
        return not _STATE["queue"] and not _STATE["inflight_cid"]


def drain_sync(conn, max_souls: int = MAX_AHEAD_CAST) -> list[str]:
    """Synchronous probe helper: pops and runs `_enrich_one` one soul at a time
    while `_STATE['queue']` is non-empty and `_still_bound_for(conn, fort_id)` holds."""
    import time
    from db import idle_engine

    conn = world_manager.live_conn(conn)
    if conn is None:
        return []
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        with _LOCK:
            if not _STATE["inflight_cid"] and not _STATE["worker_active"]:
                break
        time.sleep(0.005)

    done = []
    limit = max(0, int(max_souls))
    while len(done) < limit:
        with _LOCK:
            if not _STATE["queue"]:
                break
            fort_id = _STATE["fort_id"]
        if not fort_id:
            cancel_ahead("no_longer_bound")
            break
        with _kuzu_section("arrival_prep_sync_check", conn) as live:
            if live is None:
                break
            if not _still_bound_for(live, fort_id):
                cancel_ahead("no_longer_bound")
                break
        cid = ""
        with _LOCK:
            if _STATE["fort_id"] != fort_id:
                break
            while _STATE["queue"]:
                cand = _STATE["queue"].pop(0)
                if cand not in idle_engine._ENRICH_INFLIGHT:
                    cid = cand
                    break
            if not cid:
                break
            _STATE["inflight_cid"] = cid
            idle_engine._ENRICH_INFLIGHT.add(cid)
        try:
            if _enrich_one(conn, fort_id, cid):
                done.append(cid)
        finally:
            with _LOCK:
                idle_engine._ENRICH_INFLIGHT.discard(cid)
                if _STATE["inflight_cid"] == cid:
                    _STATE["inflight_cid"] = ""
    return done
