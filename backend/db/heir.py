"""Succession candidates, pending state, and post-commit hand-over (Epic A — The Heir)."""
from datetime import date as _date_cls
import json
import zlib

from db import houses

TIER_ORDER = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}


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


def _cousin_id_for(title_id, dead_cid):
    seed = f"{title_id}|cousin|{dead_cid}"
    return f"ch_{zlib.crc32(seed.encode()) & 0xFFFFFFFF:08x}"


def _where_name(conn, cid):
    row = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.name, l.type ORDER BY l.id LIMIT 1",
        {"id": cid},
    )
    if not row:
        row = _one(
            conn,
            "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(l:LocationNode) "
            "RETURN l.id, l.name, l.type ORDER BY l.id LIMIT 1",
            {"id": cid},
        )
    if row:
        lid, lname, ltype = row[0], row[1] or "", row[2] or ""
        cur_id, cur_name, cur_type = lid, lname, ltype
        for _ in range(5):
            if cur_type in ("Fortification", "Settlement", "Village", "County"):
                return cur_name
            up = _one(
                conn,
                "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                "RETURN p.id, p.name, p.type ORDER BY p.id LIMIT 1",
                {"id": cur_id},
            )
            if not up:
                break
            cur_id, cur_name, cur_type = up[0], up[1] or "", up[2] or ""
        return cur_name or lname
    cap = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode)"
        "-[:CAPITAL_LOCATION]->(l:LocationNode) "
        "RETURN l.name ORDER BY l.id LIMIT 1",
        {"id": cid},
    )
    return (cap[0] or "") if cap else ""


def _dead_titles_and_successors(conn, dead_cid):
    """Return [{id, name, tier, successor_id, via}] for dead_cid's titles,
    sorted highest tier first. Works both before resolve_succession (while
    dead_cid still holds the titles) and after (via ev_death_<dead_cid>)."""
    from db import death_engine

    held = _rows(
        conn,
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id, t.name, t.tier, t.succession_law",
        {"id": dead_cid},
    )
    if held:
        held.sort(key=lambda r: -TIER_ORDER.get(r[2], 0))
        out = []
        for tid, tname, tier, law in held:
            line = death_engine.line_of_succession(conn, dead_cid, law, cap=1)
            if line:
                succ, via = line[0], "blood"
            else:
                esc = death_engine._escheat_target(conn, tid)
                if esc:
                    succ, via = esc, "escheat"
                else:
                    succ, via = _cousin_id_for(tid, dead_cid), "cousin"
            out.append({
                "id": tid,
                "name": tname or "",
                "tier": tier or "Count",
                "successor_id": succ or "",
                "via": via,
            })
        return out

    ev_row = _one(
        conn,
        "MATCH (e:EventNode {id: $id}) RETURN e.detail",
        {"id": f"ev_death_{dead_cid}"},
    )
    if not ev_row or not ev_row[0]:
        return []
    try:
        det = json.loads(ev_row[0]) if isinstance(ev_row[0], str) else {}
    except (TypeError, ValueError):
        return []
    out = []
    for t in (det or {}).get("titles") or []:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        tid = t["id"]
        trow = _one(conn, "MATCH (t:TitleNode {id: $id}) RETURN t.name, t.tier",
                    {"id": tid})
        tname = t.get("name") or (trow[0] if trow else "") or ""
        tier = (trow[1] if trow else None) or "Count"
        out.append({
            "id": tid,
            "name": tname,
            "tier": tier,
            "successor_id": t.get("successor_id") or "",
            "via": t.get("via") or "",
        })
    out.sort(key=lambda d: -TIER_ORDER.get(d["tier"], 0))
    return out


def candidates(conn, dead_cid) -> list[dict]:
    """Return playable succession candidates for `dead_cid`, default first.

    (1) The blood successor of the dead man's highest title (always, even if
        his house differs) — the default.
    (2) Every other living title holder (child or adult) whose house
        (houses.house_of_row) equals the dead man's house, ordered by highest
        tier then age.
    A minted cousin (via == 'cousin') is never a candidate, nor is a liege who
    took a title by escheat unless he is himself of the house.
    """
    if not conn or not dead_cid:
        return []
    drow = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN c.name, coalesce(c.dynasty, ''), coalesce(c.is_noble, false)",
        {"id": dead_cid},
    )
    if not drow:
        return []
    dead_name, dead_dynasty, dead_noble = (
        drow[0] or "", drow[1] or "", bool(drow[2])
    )
    today = _today(conn)
    dead_titles = _dead_titles_and_successors(conn, dead_cid)
    dead_house = houses.house_of_row(
        dead_dynasty, dead_name, dead_noble, bool(dead_titles)
    )

    cousin_cids = {
        dt["successor_id"] for dt in dead_titles
        if dt.get("via") == "cousin" and dt.get("successor_id")
    }
    for dt in dead_titles:
        cousin_cids.add(_cousin_id_for(dt["id"], dead_cid))

    # Map of cid -> char metadata and map of cid -> {tid: (tid, tname, tier)}
    char_info = {}
    titles_by_cid = {}

    def _load_char(cid):
        if cid in char_info:
            return char_info[cid]
        row = _one(
            conn,
            "MATCH (c:Character {id: $id}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, coalesce(c.dynasty, ''), "
            "coalesce(c.is_noble, false), c.dob",
            {"id": cid},
        )
        if not row:
            char_info[cid] = None
            return None
        info = {
            "cid": row[0],
            "name": row[1] or "",
            "dynasty": row[2] or "",
            "is_noble": bool(row[3]),
            "dob": row[4],
        }
        char_info[cid] = info
        return info

    # All living title holders in the world
    for r in _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE c.id <> $dead AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, coalesce(c.dynasty, ''), "
        "coalesce(c.is_noble, false), c.dob, t.id, t.name, t.tier "
        "ORDER BY c.id, t.id",
        {"dead": dead_cid},
    ):
        cid, cname, cdyn, cnoble, cdob, tid, tname, ttier = r
        if cid not in char_info:
            char_info[cid] = {
                "cid": cid,
                "name": cname or "",
                "dynasty": cdyn or "",
                "is_noble": bool(cnoble),
                "dob": cdob,
            }
        if _cousin_id_for(tid, dead_cid) == cid:
            cousin_cids.add(cid)
        titles_by_cid.setdefault(cid, {})[tid] = (tid, tname or "", ttier or "Count")

    # Include titles passing from dead_cid in this death (when called before
    # resolve_succession has moved HOLDS_TITLE edges).
    for dt in dead_titles:
        succ = dt.get("successor_id")
        via = dt.get("via")
        if not succ or succ == dead_cid or via == "cousin" or succ in cousin_cids:
            continue
        info = _load_char(succ)
        if not info:
            continue
        if via == "escheat":
            # An escheat target only counts if he is himself of the dead man's house.
            # Check his house without any newly founded house on the escheated title.
            existing_titles = titles_by_cid.get(succ, {})
            if not (dead_house and houses.house_of_row(
                    info["dynasty"], info["name"], info["is_noble"],
                    bool(existing_titles)) == dead_house):
                continue
        titles_by_cid.setdefault(succ, {})[dt["id"]] = (
            dt["id"], dt["name"], dt["tier"]
        )

    # (1) Blood successor of the dead man's HIGHEST title
    top_blood = None
    if dead_titles and dead_titles[0].get("via") == "blood":
        cand1 = dead_titles[0].get("successor_id")
        if cand1 and cand1 != dead_cid and cand1 not in cousin_cids:
            if _load_char(cand1) is not None:
                top_blood = cand1

    # (2) Every other living title holder whose house == dead_house
    escheat_only = {
        dt["successor_id"] for dt in dead_titles
        if dt.get("via") == "escheat" and dt.get("successor_id")
    }
    escheat_tids = {
        dt["id"] for dt in dead_titles if dt.get("via") == "escheat"
    }
    group2 = []
    if dead_house:
        for cid, tmap in titles_by_cid.items():
            if not tmap or cid == dead_cid or cid == top_blood or cid in cousin_cids:
                continue
            info = _load_char(cid)
            if not info:
                continue
            if cid in escheat_only:
                # If resolve_succession already ran found_for_title on an escheat
                # target who previously had no house of his own, verify he wasn't
                # only given dead_house by the escheated title alone.
                own_tids = set(tmap.keys()) - escheat_tids
                if not own_tids and not info["is_noble"]:
                    continue
            ch_house = houses.house_of_row(
                info["dynasty"], info["name"], info["is_noble"], True
            )
            if ch_house != dead_house:
                continue
            max_tier = max((TIER_ORDER.get(t[2], 0) for t in tmap.values()), default=0)
            age = _age_on(info["dob"], today)
            group2.append((
                -max_tier,
                -(age if age is not None else -1),
                info["dob"] or _date_cls.max,
                cid,
            ))
    group2.sort()

    ordered_cids = ([top_blood] if top_blood else []) + [g[3] for g in group2]
    out = []
    for idx, cid in enumerate(ordered_cids):
        info = _load_char(cid)
        if not info:
            continue
        tmap = titles_by_cid.get(cid) or {}
        sorted_titles = sorted(
            tmap.values(), key=lambda t: (-TIER_ORDER.get(t[2], 0), t[0])
        )
        out.append({
            "cid": cid,
            "name": info["name"],
            "age": _age_on(info["dob"], today),
            "titles": [t[1] for t in sorted_titles if t[1]],
            "where": _where_name(conn, cid),
            "is_default": idx == 0,
        })
    return out


def _release_player_journeys(conn, cid):
    """Turn every player journey `cid` leads into an NPC journey he still
    leads (kind npc_return, auto) - for a living man who stops being played."""
    from db import heir_travel
    journeys = heir_travel._load_journeys(conn)
    changed = False
    for j in journeys or []:
        if not isinstance(j, dict) or not j.get("is_player"):
            continue
        leader = (j.get("party") or {}).get("leader") or j.get("char_id")
        if leader != cid:
            continue
        j["is_player"] = False
        j["kind"] = "npc_return"
        j["auto"] = True
        j["pending_event"] = None
        if j.get("state") in ("at_stop", "event"):
            j["state"] = "riding"
        changed = True
    if changed:
        heir_travel._save_journeys(conn, journeys)
    return changed


def on_succeeded(conn, old_pid, new_pid, *, locations=None, cause="",
                 at_minute=0, first=True) -> dict:
    """Post-commit orchestrator when succession passes play from `old_pid` to `new_pid`."""
    res = {"old_pid": old_pid, "new_pid": new_pid, "first": bool(first)}
    try:
        from db import heir_session
        heir_session.reset(conn, old_pid, new_pid, locations=locations,
                           first=first)
    except Exception as exc:
        print(f"[heir] heir_session.reset skipped: {exc}")
    try:
        from db import heir_seat
        heir_seat.rekey(conn, old_pid, new_pid)
    except Exception as exc:
        print(f"[heir] heir_seat.rekey skipped: {exc}")
    # The new lord's bars switch on as the player's (an NPC's may never have
    # been live: the bench's first heir woke "starving" and "exhausted" on
    # bars that had never run). Idempotent: a live bar is left as it stands.
    try:
        from db import needs
        _now = at_minute or 0
        if not _now:
            _crow = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
            if _crow and _crow[0]:
                _now = _crow[0].toordinal() * 1440 + int(_crow[1] or 0)
        needs.activate_player(conn, new_pid, int(_now))
    except Exception as exc:
        print(f"[heir] needs.activate_player skipped: {exc}")
    try:
        from db import petitions
        petitions.on_player_changed(conn, old_pid, new_pid)
    except Exception as exc:
        print(f"[heir] petitions.on_player_changed skipped: {exc}")
    try:
        from db import regency
        regency.on_succession(conn, new_pid)
    except Exception as exc:
        print(f"[heir] regency.on_succession skipped: {exc}")
    if not first and old_pid:
        # The spy staff follow the player chosen at the screen (the death/deposition handed them to the default
        # candidate; a pick of another ruler moves them on; idempotent when old_pid already handed them over).
        try:
            from db import spy_staff
            spy_staff.on_player_changed(conn, old_pid, new_pid)
        except Exception as exc:
            print(f"[heir] spy staff handover skipped: {exc}")
        # A PICK (choose): the previous player is ALIVE - the default heir the
        # player passed over. His ride home (bring_home started one for him as
        # the player) stays his: an NPC journey he leads, never "the dead
        # man's party" (convert_dead_party treats any player journey not led
        # by the new player as the corpse's, and would strip him from it).
        try:
            _release_player_journeys(conn, old_pid)
        except Exception as exc:
            print(f"[heir] previous player's journey not released: {exc}")
    try:
        from db import heir_travel
        res["travel"] = heir_travel.bring_home(
            conn, new_pid, locations=locations,
            old_pid=old_pid if first else None)
    except Exception as exc:
        print(f"[heir] heir_travel.bring_home skipped: {exc}")
    if first:
        try:
            from db import journal_item
            res["journal_item"] = journal_item.mint(conn, old_pid, new_pid)
        except Exception as exc:
            print(f"[heir] journal_item.mint skipped: {exc}")
    else:
        # the player's pick is made: the counties that passed while the screen was up are asked now
        # (a first=True hand-over leaves them queued until the screen is acknowledged - ack below)
        try:
            from db import faith_policy
            faith_policy.flush_pending(conn, force=True)
        except Exception as exc:
            print(f"[heir] inherited-county faith questions skipped: {exc}")
    return res


def pending(conn) -> dict | None:
    """Return the parsed GameState.succession dict when state == 'pending', else None."""
    if not conn:
        return None
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.succession")
    except Exception:
        return None
    if not row or not row[0]:
        return None
    try:
        data = json.loads(row[0]) if isinstance(row[0], str) else None
    except (TypeError, ValueError):
        return None
    if isinstance(data, dict) and data.get("state") == "pending":
        # A candidate who died since the screen was drawn (two deaths in one
        # day pass) is not offered: picking him would only refuse (Argon R1).
        cands = data.get("candidates")
        if isinstance(cands, list) and cands:
            ids = [c.get("cid") for c in cands if isinstance(c, dict) and c.get("cid")]
            if ids:
                alive = {r[0] for r in _rows(
                    conn, "MATCH (c:Character) WHERE c.id IN $ids "
                          "AND coalesce(c.is_dead, false) = false RETURN c.id",
                    {"ids": ids})}
                data["candidates"] = [c for c in cands
                                      if isinstance(c, dict) and c.get("cid") in alive]
        return data
    return None


def choose(conn, cid, *, locations=None) -> dict:
    """Move the Player role from the current player to `cid` (must be in candidates),
    set `cid`'s is_placeholder=false, update GameState.succession.new_pid, and call
    on_succeeded(current, cid, first=False)."""
    from db.death_engine import ensure_schema

    ensure_schema(conn)
    if not cid:
        raise ValueError("Missing candidate cid")
    pend = pending(conn)
    valid_cids = set()
    if pend and isinstance(pend.get("candidates"), list):
        valid_cids.update(
            c.get("cid") for c in pend["candidates"]
            if isinstance(c, dict) and c.get("cid")
        )
    if pend and pend.get("old_pid"):
        valid_cids.update(c["cid"] for c in candidates(conn, pend["old_pid"]))
    if cid not in valid_cids:
        raise ValueError(f"Character {cid} is not a valid succession candidate")

    ch_row = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles",
        {"id": cid},
    )
    if not ch_row:
        raise ValueError(f"Candidate {cid} is not alive")

    prow = _one(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles ORDER BY c.id LIMIT 1",
    )
    current_pid = prow[0] if prow else (pend.get("new_pid") if pend else "")
    if current_pid == cid:
        # He is the player already (the default taken, or a second click):
        # nothing to move, nothing to reset - a re-run would wipe his own
        # affairs and start his ride home twice (Argon R1).
        out = dict(pend) if isinstance(pend, dict) else {"state": "pending"}
        out["new_pid"] = cid
        return out

    conn.execute("BEGIN TRANSACTION")
    try:
        if current_pid and current_pid != cid:
            cur_row = _one(
                conn,
                "MATCH (c:Character {id: $id}) RETURN c.roles",
                {"id": current_pid},
            )
            if cur_row:
                cur_roles = [r for r in (cur_row[0] or []) if r != "Player"]
                conn.execute(
                    "MATCH (c:Character {id: $id}) SET c.roles = $roles",
                    {"id": current_pid, "roles": cur_roles},
                )
        t_row = _one(
            conn,
            "MATCH (c:Character {id: $id}) RETURN c.roles",
            {"id": cid},
        )
        t_roles = [r for r in ((t_row[0] if t_row else None) or []) if r != "Heir"]
        if "Player" not in t_roles:
            t_roles.append("Player")
        conn.execute(
            "MATCH (c:Character {id: $id}) "
            "SET c.roles = $roles, c.is_placeholder = false",
            {"id": cid, "roles": t_roles},
        )
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise

    if pend is not None:
        pend["new_pid"] = cid
        conn.execute(
            "MATCH (g:GameState) SET g.succession = $s",
            {"s": json.dumps(pend)},
        )

    on_succeeded(
        conn,
        current_pid or (pend.get("old_pid") if pend else ""),
        cid,
        locations=locations,
        cause=(pend.get("cause") or "") if pend else "",
        at_minute=int(pend.get("at_minute") or 0) if pend else 0,
        first=False,
    )
    # The dead lord's journal follows whoever goes on as the player (mint is
    # idempotent and re-points OWNS_ITEM); the author is the DEAD man, not the
    # passed-over heir on_succeeded was just handed as old_pid.
    if pend and pend.get("old_pid") and pend.get("cause") != "deposed":
        try:
            from db import journal_item
            journal_item.mint(conn, pend["old_pid"], cid)
        except Exception as exc:
            print(f"[heir] journal re-homing skipped: {exc}")
    out = dict(pend) if isinstance(pend, dict) else {"state": "pending", "new_pid": cid}
    out["new_pid"] = cid
    return out


def ack(conn) -> None:
    """Clear GameState.succession."""
    if not conn:
        return
    from db.death_engine import ensure_schema

    ensure_schema(conn)
    conn.execute("MATCH (g:GameState) SET g.succession = ''")
    try:
        from db import faith_policy
        faith_policy.flush_pending(conn)
    except Exception as exc:
        print(f"[heir] inherited-county faith questions skipped: {exc}")


def _deposed_candidates(conn, old_pid: str, old_house: str, claimant_cid: str = "",
                        allow_claimant: bool = False) -> list[dict]:
    """Living rulers of a deposed player's house, claimant first when of it (OI-2152: rulers only)."""
    if not conn or not old_house:
        return []
    rows = _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                       "WHERE c.id <> $o AND coalesce(c.is_dead, false) = false "
                       "RETURN c.id, c.name, coalesce(c.dynasty, ''), coalesce(c.is_noble, false), "
                       "c.dob, t.name, t.tier ORDER BY c.id, t.id", {"o": old_pid})
    by: dict[str, dict] = {}
    for cid, name, dyn, noble, dob, tname, tier in rows:
        e = by.setdefault(cid, {"cid": cid, "name": name or "", "dyn": dyn, "noble": bool(noble),
                                "dob": dob, "titles": []})
        e["titles"].append((tname or "", tier or "Count"))
    today, out = _today(conn), []
    for cid, e in by.items():
        if (cid == claimant_cid and not allow_claimant) or houses.house_of_row(e["dyn"], e["name"], e["noble"], True) != old_house:
            continue
        top = max((TIER_ORDER.get(t[1], 0) for t in e["titles"]), default=0)
        out.append((0 if cid == claimant_cid else 1, -top, e["dob"].toordinal() if e["dob"] else 10 ** 9, cid, e))
    out.sort(key=lambda x: x[:4])
    return [{"cid": cid, "name": e["name"], "age": _age_on(e["dob"], today),
             "titles": [t[0] for t in sorted(e["titles"], key=lambda t: -TIER_ORDER.get(t[1], 0)) if t[0]],
             "where": _where_name(conn, cid), "is_default": i == 0}
            for i, (_a, _b, _c, cid, e) in enumerate(out)]


def on_player_deposed(conn, old_pid: str, old_name: str, old_house: str, claimant: dict | None,
                      day_ord: int, *, title_names: list[str] | None = None,
                      allow_claimant: bool = False) -> dict:
    """Shared door when a living player loses their last title (risings, plot_depose, war peace).
    Never leaves a landless Player: latches pending succession or triggers game over ('deposed')."""
    from db import council_engine, death_engine, death_narrative
    claimant_cid = (str(claimant.get("cid") or claimant.get("id") or "")
                    if isinstance(claimant, dict) else str(claimant or ""))
    if not old_name or not old_house:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.dynasty, ''), "
                         "coalesce(c.is_noble, false)", {"c": old_pid})
        if row:
            old_name = old_name or str(row[0] or "")
            old_house = old_house or houses.house_of_row(row[1] or "", old_name, bool(row[2]), True)
    at_min = int(day_ord) * 1440
    cands = _deposed_candidates(conn, old_pid, old_house, claimant_cid, allow_claimant=allow_claimant)
    death_engine.ensure_schema(conn)
    if not cands:
        council_engine.on_lord_gone(conn, old_pid, None)
        conn.execute("MATCH (g:GameState) SET g.succession = ''")
        death_narrative.trigger_game_over(conn, "deposed", at_min, title_names=title_names)
        for mod, fn, args in (("spy_staff", "on_player_changed", (conn, old_pid, None)),
                              ("plot_betray", "settle_held_escrows", (conn, old_pid, at_min))):
            try:
                getattr(__import__(f"db.{mod}", fromlist=[fn]), fn)(*args)
            except Exception as exc:
                print(f"[heir] deposed cleanup {mod}.{fn} skipped: {exc}")
        return {"succession": None, "game_over": death_narrative.game_over_payload(conn)}
    new_pid = cands[0]["cid"]
    roles = (_one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": old_pid}) or [[]])[0] or []
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                 {"c": old_pid, "r": [r for r in roles if r != "Player"]})
    nroles = [r for r in ((_one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": new_pid})
                           or [[]])[0] or []) if r != "Heir"]
    if "Player" not in nroles:
        nroles.append("Player")
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_placeholder = false",
                 {"c": new_pid, "r": nroles})
    payload = {"state": "pending", "old_pid": old_pid, "old_name": old_name, "cause": "deposed",
               "at_minute": at_min, "new_pid": new_pid, "candidates": cands}
    try:
        payload["epitaph"] = death_narrative.epitaph(conn, old_pid, "deposed", at_min, title_names=title_names)
    except Exception:
        pass
    conn.execute("MATCH (g:GameState) SET g.succession = $s", {"s": json.dumps(payload)})
    council_engine.on_lord_gone(conn, old_pid, new_pid if new_pid == claimant_cid else None)
    for mod, fn, args, kw in (("heir_session", "reset", (conn, old_pid, new_pid), {"first": True}),
                              ("spy_staff", "on_player_changed", (conn, old_pid, new_pid), {}),
                              ("plot_betray", "settle_held_escrows", (conn, old_pid, at_min), {})):
        try:
            getattr(__import__(f"db.{mod}", fromlist=[fn]), fn)(*args, **kw)
        except Exception as exc:
            print(f"[heir] deposed handoff {mod}.{fn} skipped: {exc}")
    on_succeeded(conn, old_pid, new_pid, cause="deposed", at_minute=at_min, first=False)
    return {"succession": payload, "game_over": None}
