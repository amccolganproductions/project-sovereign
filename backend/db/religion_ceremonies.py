"""
religion_ceremonies.py — minting and casting of religious rites.

Every ceremony is a drama TEMPLATES entry (so render_text, witnessing and
the rumor machinery work untouched) but NONE of them enter the standalone
seeding weights — they are all externally minted with a pinned start minute,
exactly like funerals. This module owns WHO stands where (officiant +
congregation); the mechanical effects (piety, stress) land in
drama_engine._resolve_ceremony via religion.grant_piety.

Determinism: event ids are evh_{fort}_{day_ordinal}_{rite_key} —
check-before-create, so catch-up and re-runs converge like _seed_day.
The player is NEVER in a congregation (beats must not pin him); attendance
is detected live instead and rewarded at resolution.
"""

import json

from db import holy_day
from db import religion
from db import religion_calendar
from db import religion_catalog as catalog

CONGREGATION_CAP = 10

_SECULAR_OFFICER_ROLES = ("Chancellor", "Steward", "Seneschal", "Chamberlain",
                          "Marshal", "Spymaster")
_SECULAR_OFFICER_KEYS = ("chancellor", "steward", "seneschal", "chamberlain",
                         "marshal", "spymaster", "foreman")


def _congregation(conn, fort_id, roster, faith_id, officiant_cid, player_id):
    """Up to CONGREGATION_CAP co-religionist souls of the fort — the Zealous
    first, then officers and family, deterministic order. Secret heretics
    attend too: showing up IS their cover."""
    try:
        same_faith = {r[0] for r in religion._rows(
            conn,
            "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode {id: $rid}) "
            "WHERE coalesce(c.excommunicated, false) = false "
            "RETURN c.id", {"rid": faith_id})}
    except Exception:
        same_faith = {r[0] for r in religion._rows(
            conn,
            "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode {id: $rid}) "
            "RETURN c.id", {"rid": faith_id})}
    ranked = sorted(
        roster,
        key=lambda m: (0 if "Zealous" in (m.get("traits") or set()) else 1,
                       0 if m.get("rank") in ("officer", "family") else 1,
                       m.get("cid") or ""))
    out = []
    for m in ranked:
        cid = m.get("cid")
        if not cid or cid == officiant_cid or cid == player_id:
            continue
        if cid not in same_faith:
            continue
        out.append(cid)
        if len(out) >= CONGREGATION_CAP:
            break
    return out


def _officiant(conn, roster, faith_id):
    """The fort's clergy: the chaplain-role member first, else any soul whose
    roles carry one of this faith's clergy titles. None -> no rite."""
    chaplain = next((m for m in roster if m.get("role_key") == "chaplain"), None)
    if chaplain:
        return chaplain
    titles = {catalog.clergy_title(faith_id, r)
              for r in ("shrine", "parish", "prelate", "monastic", "court")}
    titles.discard(None)
    for m in roster:
        if titles & set(m.get("roles") or []):
            return m
    return None


def _player_id(conn):
    prow = religion._one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                               "RETURN p.id LIMIT 1")
    return prow[0] if prow else None


def _mint_rite(conn, de, fort_id, day, pools, rite_key, officiant, partner,
               at_hour, extra_detail):
    """One pinned ceremony beat + its detail block. Deterministic id;
    check-before-create. Returns 1 if newly minted."""
    ev_id = f"evh_{fort_id}_{day.toordinal()}_{rite_key}"
    if de._event_exists(conn, ev_id):
        return 0
    made = de._create_beat_event(
        conn, fort_id, ev_id, rite_key,
        officiant, partner, day, pools,
        at_abs=day.toordinal() * 1440 + int(round(at_hour * 60)))
    if not made:
        return 0
    row = religion._one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                        {"id": made})
    det = json.loads(row[0] or "{}") if row else {}
    det.update(extra_detail)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": made, "d": json.dumps(det)})
    return 1


def _secular_host(conn, de, fort_id, roster, player_id):
    """The secular host of a hall revel: the fort's lord when he is an NPC at
    home (the player is never pinned by a beat), else the senior secular officer
    of the household."""
    from db.ages import ADULT_AGE
    from db.schedule_model import CLERGY_ROLES

    held = holy_day.confined_among(conn, [m.get("cid") for m in roster if m.get("cid")])
    by_cid = {m["cid"]: m for m in roster
              if m.get("cid") and m["cid"] != player_id and m["cid"] not in held}
    lord = de._fort_lord(conn, fort_id)
    if lord and lord.get("cid") and lord["cid"] != player_id:
        lcid = lord["cid"]
        if lcid in by_cid:
            return {"cid": lcid, "name": lord.get("name") or by_cid[lcid].get("name") or "the lord"}
        if lcid not in holy_day.confined_among(conn, [lcid]):
            dead_row = religion._one(
                conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
                {"id": lcid})
            away = set()
            try:
                from db import war_engine
                away = set(war_engine.away_cids(conn) or ())
            except Exception:
                away = set()
            if dead_row and not bool(dead_row[0]) and lcid not in away:
                return {"cid": lcid, "name": lord.get("name") or "the lord"}
    eligible = [m for m in roster
                if m.get("cid") and m["cid"] in by_cid
                and m.get("role_key") != "chaplain"
                and not (set(m.get("roles") or ()) & CLERGY_ROLES)]
    for rname in _SECULAR_OFFICER_ROLES:
        cand = [m for m in eligible if rname in (m.get("roles") or ())]
        if cand:
            m = sorted(cand, key=lambda x: x["cid"])[0]
            return {"cid": m["cid"], "name": m.get("name") or rname.lower()}
    for rkey in _SECULAR_OFFICER_KEYS:
        cand = [m for m in eligible if m.get("role_key") == rkey]
        if cand:
            m = sorted(cand, key=lambda x: x["cid"])[0]
            return {"cid": m["cid"], "name": m.get("name") or "the steward"}
    for m in sorted(eligible, key=lambda x: x["cid"]):
        if m.get("rank") == "officer":
            return {"cid": m["cid"], "name": m.get("name") or "the steward"}
    for m in sorted(eligible, key=lambda x: x["cid"]):
        age = m.get("age")
        if (30 if age is None else age) >= ADULT_AGE:
            return {"cid": m["cid"], "name": m.get("name") or "someone"}
    return None


# The New Year revel starts at 17:30: the Day-1 council sits 15:00-17:00 and the lord cannot
# be at both (crime-flow B2). Major religious feasts keep their 16:00 (seed_holy_day).
NEW_YEAR_REVEL_HOUR = 17.5


def _secular_congregation(conn, fort_id, day, roster, host_cid, player_id):
    """Up to CONGREGATION_CAP household souls not on a bound post at the revel's start
    (NEW_YEAR_REVEL_HOUR, 17:30)."""
    from db.ages import is_infant
    from db.schedule_model import CASTLE_DAY
    from db import snapshot_facts as sf

    cids = [m.get("cid") for m in roster if m.get("cid")]
    held = holy_day.confined_among(conn, cids)
    try:
        from db import outings
        away = set(outings.away_cids(conn, fort_id, day,
                                     int(round(NEW_YEAR_REVEL_HOUR * 60))) or ())
    except Exception:
        away = set()
    ranked = sorted(
        roster,
        key=lambda m: (0 if m.get("rank") in ("family", "officer", "courtier") else 1,
                       m.get("cid") or ""))
    free, hall_ok = [], []
    for m in ranked:
        cid = m.get("cid")
        if not cid or cid == host_cid or cid == player_id or cid in held or cid in away:
            continue
        if m.get("dob") is not None and is_infant(m.get("age")):
            continue
        rkey = m.get("role_key")
        if sf.shift_end(rkey, cid, int(NEW_YEAR_REVEL_HOUR)) is None:   # posts turn on the hour
            free.append(cid)
            if len(free) >= CONGREGATION_CAP:
                break
        elif (CASTLE_DAY.get(rkey) or (0, 0, ""))[2] in ("great_hall", "@family"):
            hall_ok.append(cid)
    return free if free else hall_ok[:CONGREGATION_CAP]


def seed_new_year_revel(conn, fort_id, day, roster=None, pools=None):
    """Mint ONLY the 17:30 secular New Year's Day hall revel for `fort_id`.
    Idempotent (cheap _event_exists check first); requires neither faith nor clergy."""
    if not fort_id or not holy_day.is_new_year(day):
        return 0
    from db import drama_engine as de
    ev_id = f"evh_{fort_id}_{day.toordinal()}_feast_revel"
    if de._event_exists(conn, ev_id):
        return 0
    if pools is None:
        from db.schedule_model import build_castle_pools
        pools = build_castle_pools(conn, fort_id)
    if not pools or not pools[0]:
        return 0
    if roster is None:
        roster = de._load_roster(conn, fort_id)
    player_id = _player_id(conn)
    host = _secular_host(conn, de, fort_id, roster, player_id)
    if not host:
        return 0
    congregation = _secular_congregation(conn, fort_id, day, roster,
                                         host["cid"], player_id)
    detail = {
        "congregation": congregation,
        "feast_name": holy_day.NEW_YEAR_FEAST["name"],
        "feast_key": holy_day.NEW_YEAR_FEAST["key"],
        "secular": True,
    }
    made = _mint_rite(conn, de, fort_id, day, pools, "feast_revel",
                      host, None, NEW_YEAR_REVEL_HOUR, detail)
    if made:
        de.bump_pin_epoch()
    return made


def seed_holy_day(conn, fort_id, day, roster, pools):
    """Called from drama's ensure_seeded day loop, right after _seed_day.
    Mints the fort's weekly office and any annual feast falling on `day`
    (solemn rite in the morning — a blót for the old faiths — and a hall
    revel for major feasts). On 1 January, mints the secular New Year hall
    revel regardless of faith or clergy. Returns beats created."""
    from db import drama_engine as de

    made = 0
    if holy_day.is_new_year(day):
        made += seed_new_year_revel(conn, fort_id, day, roster=roster, pools=pools)

    faith_id = religion.fort_faith(conn, fort_id)
    if not faith_id:
        return made
    entry = catalog.get(faith_id)
    officiant = _officiant(conn, roster, faith_id)
    if not officiant:
        return made  # no clergy, no religious rites — silently

    player_id = _player_id(conn)
    congregation = _congregation(conn, fort_id, roster, faith_id,
                                 officiant["cid"], player_id)
    base_detail = {
        "congregation": congregation,
        "faith": faith_id,
        "rite_style": entry["adjective"].lower(),
    }
    off = {"cid": officiant["cid"],
           "name": officiant.get("name") or "the chaplain"}

    slot = religion_calendar.service_slot(faith_id)
    if slot is not None and day.weekday() == slot[0]:
        made += _mint_rite(conn, de, fort_id, day, pools, "holy_service",
                           off, None, slot[1], base_detail)

    for feast in religion_calendar.feasts_for(faith_id, day):
        fd = dict(base_detail)
        fd["feast_name"] = feast["name"]
        fd["feast_key"] = feast["key"]
        solemn = "blot_ceremony" if entry["doctrine"].get("blot") else "feast_rite"
        hour = 17 if solemn == "blot_ceremony" else 9
        made += _mint_rite(conn, de, fort_id, day, pools, solemn,
                           off, None, hour, fd)
        if feast.get("tier") == "major" and solemn != "blot_ceremony":
            made += _mint_rite(conn, de, fort_id, day, pools, "feast_revel",
                               off, None, 16, fd)
    return made


def schedule_wedding(conn, fort_id, a_cid, b_cid, day):
    """The visible half of a marriage (the edges are the matchmaking
    engine's). Venue and words follow the groom's faith. Returns the event
    id or None (no clergy / no rooms — the marriage still stands)."""
    from db import drama_engine as de
    from db.schedule_model import build_castle_pools

    pools = build_castle_pools(conn, fort_id)
    if not pools[0]:
        return None
    roster = de._load_roster(conn, fort_id)
    faith_id = religion.religion_of(conn, a_cid)[0] or \
        religion.fort_faith(conn, fort_id)
    officiant = _officiant(conn, roster, faith_id)
    if not officiant:
        return None
    names = {}
    for cid in (a_cid, b_cid):
        row = religion._one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                            {"id": cid})
        names[cid] = row[0] if row else "someone"
    player_id = _player_id(conn)
    ev_id = f"evw_{fort_id}_{day.toordinal()}_{a_cid[:8]}_{b_cid[:8]}"
    if de._event_exists(conn, ev_id):
        return ev_id
    made = de._create_beat_event(
        conn, fort_id, ev_id, "wedding_rite",
        {"cid": a_cid, "name": names[a_cid]},
        {"cid": b_cid, "name": names[b_cid]},
        day, pools, at_abs=day.toordinal() * 1440 + 11 * 60)
    if not made:
        return None
    row = religion._one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                        {"id": made})
    det = json.loads(row[0] or "{}") if row else {}
    det["congregation"] = _congregation(conn, fort_id, roster, faith_id,
                                        officiant["cid"], player_id)
    det["faith"] = faith_id
    det["rite_style"] = catalog.get(faith_id)["adjective"].lower()
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": made, "d": json.dumps(det)})
    return made


def schedule_vows_rite(conn, house_or_fort_id, novitiate_cid, day, *, officiant_cid="", sponsor_cid=""):
    """Schedule a vows_rite EventNode at a monastery/church/chapel (OI-4680, Kuzu Law #10)."""
    import datetime as _dt
    from db import drama_engine as de, kin, location_chain, workplace
    de.ensure_schema(conn)
    day_d = day if isinstance(day, _dt.date) else _dt.date.fromordinal(int(day))
    d_ord, hid, nov_cid = day_d.toordinal(), str(house_or_fort_id or ""), str(novitiate_cid or "")
    ev_id = f"evv_{hid or 'realm'}_{d_ord}_{nov_cid[:12]}"
    if de._event_exists(conn, ev_id): return ev_id
    crow = religion._one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.name, ''), coalesce(c.gender, '')", {"c": nov_cid})
    nov_name, gender = (str(crow[0]) or "someone", str(crow[1] or "")) if crow else ("someone", "")
    fid = catalog.resolve_id(religion.religion_of(conn, nov_cid)[0] or (religion.fort_faith(conn, hid) if hid else "") or "rel_catholic")
    cl = (catalog.get(fid) or {}).get("clergy") or {}
    vow_role = (cl.get("nun") if gender.lower().startswith("f") else cl.get("monk")) or "Monk"
    room_id, room_name, fort_id = hid, "Chapel", str(location_chain.fort_of_location(conn, hid) or hid) if hid else ""
    if hid:
        hr = religion._one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.name, '')", {"id": hid})
        if hr and hr[0]: room_name = str(hr[0])
        kids = religion._rows(conn, "MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) RETURN r.id, coalesce(r.name, '') ORDER BY r.id", {"id": hid})
        pick = next((r for r in kids if any(w in str(r[1]).lower() for w in ("chapel", "sanctuary", "altar", "church", "nave", "cloister"))), kids[0] if kids else None)
        if pick: room_id, room_name = str(pick[0]), str(pick[1] or room_name)
    ws = [w for w in workplace.workers_or_located(conn, hid) if w.get("id") and w["id"] != nov_cid] if hid else []
    off_cid = str(officiant_cid or "") or (str(ws[0]["id"]) if ws else (str((_officiant(conn, de._load_roster(conn, fort_id), fid) or {}).get("cid") or "") if fort_id else ""))
    cong = sorted(c for c in (set(kin.close_kin(conn, nov_cid, include_self=False)) | {str(w["id"]) for w in ws}) if c and c not in (nov_cid, _player_id(conn), off_cid))[:CONGREGATION_CAP]
    det = {"novitiate": nov_cid, "sponsor": str(sponsor_cid or ""), "officiant": off_cid, "house_id": hid, "faith": fid, "vow_role": vow_role, "rite_day": d_ord,
           "rite_style": catalog.get(fid)["adjective"].lower(), "congregation": cong, "purpose": f"Vows of {nov_name}", "cast": {"a": nov_cid, "a_name": nov_name, "b": off_cid or str(sponsor_cid or ""), "b_name": ""}}
    conn.execute("CREATE (e:EventNode {id: $id, description: $descr, type: 'drama_beat', fort_id: $fort, room_id: $room, room_name: $rname, subject_id: $subj, target_id: $targ, thread_id: '', template_key: 'vows_rite', state: 'scheduled', juiciness: 3, is_public: true, abs_minute: $abs, duration_min: 60, created_date: $day, rumor_t0: 0, detail: $detail})",
                 {"id": ev_id, "descr": f"{nov_name} takes holy vows as {vow_role} at {room_name}.", "fort": fort_id, "room": room_id, "rname": room_name, "subj": nov_cid, "targ": str(sponsor_cid or off_cid or ""), "abs": d_ord * 1440 + 600, "day": day_d, "detail": json.dumps(det)})
    for cid, role in ((nov_cid, "subject"), (off_cid, "officiant"), (str(sponsor_cid or ""), "target")):
        if cid and not religion._one(conn, "MATCH (c:Character {id: $c})-[r:CONNECTED_TO_EVENT]->(e:EventNode {id: $e}) RETURN r.role ORDER BY r.role LIMIT 1", {"c": cid, "e": ev_id}):
            conn.execute("MATCH (c:Character {id: $c}), (e:EventNode {id: $e}) CREATE (c)-[:CONNECTED_TO_EVENT {role: $role}]->(e)", {"c": cid, "e": ev_id, "role": role})
    return ev_id


def schedule_baptism(conn, fort_id, child_cid, day):
    """A newborn of the house is named ~7 days after the birth. Parents are
    the beat's pair; the child rides in detail (they have no lines yet)."""
    from db import drama_engine as de
    from db.schedule_model import build_castle_pools

    pools = build_castle_pools(conn, fort_id)
    if not pools[0]:
        return None
    parents = religion._rows(
        conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character {id: $k}) "
              "RETURN p.id, p.name ORDER BY p.gender DESC", {"k": child_cid})
    if not parents:
        return None
    a = {"cid": parents[0][0], "name": parents[0][1]}
    b = ({"cid": parents[1][0], "name": parents[1][1]}
         if len(parents) > 1 else None)
    roster = de._load_roster(conn, fort_id)
    faith_id = religion.religion_of(conn, child_cid)[0] or \
        religion.fort_faith(conn, fort_id)
    officiant = _officiant(conn, roster, faith_id)
    if not officiant:
        return None
    player_id = _player_id(conn)
    ev_id = f"evb_{fort_id}_{day.toordinal()}_{child_cid[:12]}"
    if de._event_exists(conn, ev_id):
        return ev_id
    made = de._create_beat_event(
        conn, fort_id, ev_id, "baptism_rite", a, b, day, pools,
        at_abs=day.toordinal() * 1440 + 10 * 60)
    if not made:
        return None
    row = religion._one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                        {"id": made})
    det = json.loads(row[0] or "{}") if row else {}
    det["congregation"] = _congregation(conn, fort_id, roster, faith_id,
                                        officiant["cid"], player_id)
    if officiant["cid"] not in det["congregation"]:
        det["congregation"].append(officiant["cid"])
    det["officiant"] = officiant["cid"]
    det["child"] = child_cid
    det["faith"] = faith_id
    det["rite_style"] = catalog.get(faith_id)["adjective"].lower()
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": made, "d": json.dumps(det)})
    return made


def set_baptism_godparent(conn, child_id, godparent_id):
    """Bind `godparent_id` onto `child_id`'s baptism_rite (scheduling at dob+7
    if absent) and add to congregation; mints deed directly if no chapel/already occurred."""
    import datetime as _dt
    from db import life_deeds as _ld
    if not child_id or not godparent_id or child_id == godparent_id:
        return {"ok": False, "error": "Invalid child or godparent."}
    crow = religion._one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, coalesce(c.is_dead, false)", {"c": child_id})
    grow = religion._one(conn, "MATCH (c:Character {id: $g}) RETURN coalesce(c.is_dead, false)", {"g": godparent_id})
    if not crow or crow[1] or not grow or grow[0]:
        return {"ok": False, "error": "Child or godparent not found or no longer living."}
    now_r = religion._one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    today, now_t = (now_r[0], int(now_r[1] or 0)) if (now_r and now_r[0]) else (None, 0)
    ev_row = religion._one(
        conn, "MATCH (e:EventNode) WHERE e.template_key = 'baptism_rite' AND e.detail CONTAINS $cid "
              "RETURN e.id, e.detail, e.state, e.room_id, e.abs_minute ORDER BY e.id LIMIT 1", {"cid": child_id})
    bap_day = (crow[0] + _dt.timedelta(days=7)) if crow[0] else None
    if not ev_row and bap_day and (today is None or bap_day > today or (bap_day == today and now_t < 600)):
        fort_id = _ld.home_fort(conn, _ld.location_of(conn, child_id))
        ev_id = schedule_baptism(conn, fort_id, child_id, bap_day) if fort_id else None
        if ev_id:
            ev_row = religion._one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id, e.detail, e.state, e.room_id, e.abs_minute ORDER BY e.id LIMIT 1", {"id": ev_id})
    if ev_row:
        ev_id, raw_det, ev_state, room_id, abs_min = ev_row
        det = json.loads(raw_det or "{}")
        det["godparent"] = godparent_id
        det["congregation"] = list(dict.fromkeys(list(det.get("congregation") or []) + [godparent_id]))
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d", {"id": ev_id, "d": json.dumps(det)})
        if ev_state == "occurred":
            _ld.record_baptism_godparent(conn, child_id, godparent_id, place_id=room_id or "",
                                         minute=int(abs_min or 0), knowers=det["congregation"])
        return {"ok": True, "child_id": child_id, "godparent_id": godparent_id, "event_id": ev_id}
    now_m = (today.toordinal() * 1440 + now_t) if today else 0
    _ld.record_baptism_godparent(conn, child_id, godparent_id, place_id=_ld.location_of(conn, child_id) or "", minute=now_m)
    return {"ok": True, "child_id": child_id, "godparent_id": godparent_id, "event_id": ""}
