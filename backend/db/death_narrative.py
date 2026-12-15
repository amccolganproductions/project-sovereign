"""
Death narrative (death & succession epic, M2): what the world SAYS and
SHOWS when a soul dies. The death engine settles the graph; this layer
settles the story — the enriched death event, witness and kin memories,
mourning, the funeral, and the news that finds the player.

Doctrine (drama engine rules apply):
  * Everything is idempotent behind detail flags / deterministic ids —
    kill() calls on_death post-commit, and the startup audit may replay it.
  * Names are knowledge: an obituary about a stranger is written from the
    player's side of the KNOWS_NAME graph ("An under-cook has died").
  * No wall clock; the death's abs_minute drives every derived time.
"""
import json
from datetime import date as _date_cls, timedelta

# News latency by distance between the death and the player (game minutes).
NEWS_SAME_FORT = 0
NEWS_SAME_COUNTY = 1440       # a day for word to walk the county
NEWS_FAR = 3 * 1440           # three days from a far realm
NEWS_LOOKBACK_DAYS = 30       # journal scan horizon

# Juiciness by prominence, applied once the death templates exist.
JUICE_RULER, JUICE_NAMED, JUICE_PLACEHOLDER = 8, 6, 4

MAX_DEATH_WITNESS_MEMORIES = 4
FUNERAL_MOURNER_CAP = 10

# Mourning drift: relation -> (stress delta, edge to sever)
MOURNING = {
    "spouse": (25, None),
    "parent": (20, None),
    "child": (20, None),
    "sibling": (12, None),
    "lover": (18, "IS_LOVER"),
    "friend": (10, None),
    "rival": (-5, "IS_RIVAL"),
}

_KIN_MEMORY = {
    "spouse": "My {rel} {name} is dead. The bed is too wide.",
    "parent": "No parent should outlive a child. {name} is gone.",
    "child": "My {rel} {name} is dead. I am nobody's child now.",
    "sibling": "{name} is dead. We quarrelled over toys once; over nothing, always.",
    "lover": "{name} is dead, and I may not even wear black for them.",
    "friend": "{name} is dead. I keep starting sentences to tell them things.",
    "rival": "{name} is dead. I will not pretend grief - but the quarrel died "
             "unsettled, and that sits ill.",
}


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _load_event(conn, ev_id):
    from db.drama_engine import _row_to_ev
    rows = _rows(
        conn,
        "MATCH (e:EventNode {id: $id}) "
        "RETURN e.id, e.template_key, e.subject_id, e.target_id, e.state, "
        "e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, e.is_public, "
        "e.room_id, e.room_name, e.detail, e.created_date, e.type",
        {"id": ev_id})
    return _row_to_ev(rows[0]) if rows else None


def _county_of(conn, loc_id):
    """Climb CONTAINS to the county around a location (or None)."""
    cur = loc_id
    for _ in range(5):
        if not cur:
            return None
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                   {"id": cur})
        if row and row[0] == "County":
            return cur
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                        "(l:LocationNode {id: $id}) RETURN p.id", {"id": cur})
        cur = up[0] if up else None
    return None


def _player(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id LIMIT 1")
    return row[0] if row else None


def _kin_of(conn, cid):
    """[(relation, kin_cid, kin_gender)] — living kin only, dedup by cid
    with the closest relation winning (dict insertion order below)."""
    out = {}

    def add(rel, rows_):
        for r in rows_:
            if r[0] not in out:
                out[r[0]] = (rel, r[0], r[1] or "")

    alive = "coalesce(k.is_dead, false) = false"
    add("spouse", _rows(conn, "MATCH (k:Character)-[:WIDOW_OF]->"
                              f"(c:Character {{id: $id}}) WHERE {alive} "
                              "RETURN DISTINCT k.id, k.gender", {"id": cid}))
    add("child", _rows(conn, "MATCH (c:Character {id: $id})-[:IS_PARENT_OF]->"
                             f"(k:Character) WHERE {alive} "
                             "RETURN DISTINCT k.id, k.gender", {"id": cid}))
    add("parent", _rows(conn, "MATCH (k:Character)-[:IS_PARENT_OF]->"
                              f"(c:Character {{id: $id}}) WHERE {alive} "
                              "RETURN DISTINCT k.id, k.gender", {"id": cid}))
    add("sibling", _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->"
                               "(c:Character {id: $id}), "
                               "(p)-[:IS_PARENT_OF]->(k:Character) "
                               f"WHERE k.id <> $id AND {alive} "
                               "RETURN DISTINCT k.id, k.gender", {"id": cid}))
    add("lover", _rows(conn, "MATCH (c:Character {id: $id})-[:IS_LOVER]-"
                             f"(k:Character) WHERE {alive} "
                             "RETURN DISTINCT k.id, k.gender", {"id": cid}))
    add("friend", _rows(conn, "MATCH (c:Character {id: $id})-[:IS_FRIEND]-"
                              f"(k:Character) WHERE {alive} "
                              "RETURN DISTINCT k.id, k.gender", {"id": cid}))
    add("rival", _rows(conn, "MATCH (c:Character {id: $id})-[:IS_RIVAL]-"
                             f"(k:Character) WHERE {alive} "
                             "RETURN DISTINCT k.id, k.gender", {"id": cid}))
    return list(out.values())


def _rel_word(rel, dead_gender):
    if rel == "spouse":
        return "husband" if dead_gender == "Male" else "wife"
    if rel == "child":
        return "father" if dead_gender == "Male" else "mother"
    return rel


# ---------------------------------------------------------------------------
# on_death — called by death_engine.kill() after commit; replay-safe.
# ---------------------------------------------------------------------------

def on_death(conn, cid, cause, at_minute, ctx, old_player_cid=None):
    from db import drama_engine as de

    ev_id = ctx.get("event_id") or f"ev_death_{cid}"
    ev = _load_event(conn, ev_id)
    if not ev:
        return
    det = ev["detail_obj"]
    if det.get("flags", {}).get("narrative_done"):
        return
    name = ctx.get("name") or "someone"
    fort_id = ctx.get("fort_id")
    successions = ctx.get("successions") or []

    # 1. Enrich the carrier now the death templates exist: real juiciness,
    #    rendered description, a cast block render_text can use.
    det["cast"] = {"a": cid, "a_name": name, "b": "", "b_name": ""}
    det.setdefault("flags", {})
    juice = (JUICE_RULER if det.get("titles")
             else (JUICE_PLACEHOLDER if ctx.get("placeholder") else JUICE_NAMED))
    ev["juiciness"] = juice
    ev["detail_obj"] = det
    descr = de.render_text(ev, "occurrence", name_a=name)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.juiciness = $j, "
                 "e.description = $d", {"id": ev_id, "j": juice, "d": descr})

    _ensure_death_deed(conn, cid, ev, fort_id, at_minute, ctx)

    # 2. Witnesses: whoever the schedule oracle put in the death room.
    if fort_id and ev["room_id"]:
        try:
            _death_witnesses(conn, de, ev, fort_id)
        except Exception as exc:
            print(f"[death] witness pass skipped: {exc}")

    # 3. Kin learn regardless of distance; grief is a write, applied once.
    #    ...except the LORD (2026-09-23): he never "just knows". Learning here
    #    would mark the death as heard before any word set out, and the word
    #    door (step 6) would then never send it — his own kin's death the one
    #    news that never reached him. He hears it by mouth or by letter, and
    #    the deed and the journal land then.
    lord = _player(conn)
    if not det["flags"].get("mourning_applied"):
        from db import deeds
        dead_gender = (_one(conn, "MATCH (c:Character {id: $id}) "
                                  "RETURN c.gender", {"id": cid}) or [""])[0]
        for rel, kin_cid, _g in _kin_of(conn, cid):
            stress_delta, sever = MOURNING[rel]
            row = _one(conn, "MATCH (k:Character {id: $id}) RETURN k.stress",
                       {"id": kin_cid})
            if row is not None:
                new = max(0, min(100, int(row[0] or 0) + stress_delta))
                conn.execute("MATCH (k:Character {id: $id}) SET k.stress = $s",
                             {"id": kin_cid, "s": new})
            if sever:
                de._delete_flag_edge(conn, cid, kin_cid, sever)
            # The heir who takes up the play (Epic A) knows at once ONLY if he
            # was there; away, he is the lord of the comment above - the word
            # (step 6) must bring it, or it never comes (Argon R1).
            if kin_cid == lord and not (old_player_cid
                                        and _heir_was_there(conn, lord, ctx, fort_id)):
                continue
            # the kin hear she died, not who killed her (deeds.heard_via ->
            # 'told_unknown', user 10-27)
            _ddid = deeds.death_id(cid)
            deeds.learn(conn, kin_cid, _ddid,
                        deeds.heard_via(conn, _ddid, kin_cid, "told"),
                        at_minute + 60)
            mem_id = f"mem_{ev_id}_kin_{kin_cid}"
            if not _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id",
                        {"id": mem_id}):
                text = _KIN_MEMORY[rel].format(
                    rel=_rel_word(rel, dead_gender), name=name)
                imp, res = (8, 9) if rel in ("spouse", "child", "parent") else (5, 4)
                conn.execute(
                    "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
                    "memory_type: 'long_term', current_date: $d, "
                    "current_time: $t, importance: $imp, "
                    "emotional_resonance: $res, moments: '', deed_id: ''})",
                    {"id": mem_id, "s": text.replace('"', "'"),
                     "d": _date_cls.fromordinal(at_minute // 1440),
                     "t": at_minute % 1440, "imp": imp, "res": res})
                conn.execute("MATCH (k:Character {id: $k}), (m:MemoryNode {id: $m}) "
                             "CREATE (k)-[:HAS_MEMORY]->(m)",
                             {"k": kin_cid, "m": mem_id})
                conn.execute("MATCH (m:MemoryNode {id: $m}), (c:Character {id: $c}) "
                             "CREATE (m)-[:ABOUT_CHARACTER]->(c)",
                             {"m": mem_id, "c": cid})
                conn.execute("MATCH (m:MemoryNode {id: $m}), (e:EventNode {id: $e}) "
                             "CREATE (m)-[:REFERS_TO_EVENT]->(e)",
                             {"m": mem_id, "e": ev_id})
        det["flags"]["mourning_applied"] = True

    # 4. When does the news reach the player, if ever? Only notable deaths
    #    travel: the titled, the player's kin, anyone the player can name.
    det["news_at"] = _news_minute(conn, cid, at_minute, fort_id, det)

    # 5. The bubble fort buries its own next morning. Heretics get no rites
    #    (that IS the sentence), a sacrifice was already given to gods, the
    #    hanged go into unhallowed ground (justice M6), and the wolf's head
    #    is left where it fell — no churchyard for the outlawed (M5).
    _cause = (ev.get("template_key") or "")[len("death_"):]
    if fort_id and fort_id == de.BUBBLE_FORT.get("id") \
            and _cause not in ("heresy", "sacrifice", "execution",
                               "slain_outlaw") \
            and not det["flags"].get("funeral_scheduled"):
        try:
            fev = _schedule_funeral(
                conn, de, ev, cid, name, at_minute, fort_id,
                old_player_cid=old_player_cid)
            if fev:
                det["flags"]["funeral_scheduled"] = True
                det["funeral_event_id"] = fev
        except Exception as exc:
            print(f"[death] funeral scheduling skipped: {exc}")

    det["flags"]["narrative_done"] = True
    ev["detail_obj"] = det
    de._save_detail(conn, ev)
    de.bump_pin_epoch()

    # 6. The word of it (2026-09-23): no banner — a servant of his house
    #    brings it if it happened at his seat, a tied house writes if not
    #    (db/word.py). After the save above: the door writes this same
    #    node's detail, and must not be overwritten by it.
    try:
        _send_death_word(conn, cid, name, ev, det, fort_id, at_minute, ctx,
                         old_player_cid=old_player_cid)
    except Exception as exc:
        print(f"[death] word of the death skipped: {exc}")


# Causes a teller may name plainly. Anything else (a knife, a cup, the rope)
# is left out of the facts: the word says who is dead, not who did it.
_PLAIN_CAUSE = {"old_age": "of old age", "illness": "of a sickness",
                "childbirth": "in childbirth", "road": "on the road",
                "war": "in war"}


def _death_facts(conn, cid, det, cause=None, turned_back=False):
    from db.word import tok
    titles = det.get("titles") or []
    how = _PLAIN_CAUSE.get(cause or "")
    who = tok(cid)
    if titles:
        first = f"{who}, who held {titles[0]['name']}, is dead"
    else:
        first = f"{who} is dead"
    facts = [first + (f", {how}." if how else ".")]
    if turned_back:
        facts.append(f"The party {who} rode with turned back on the road, "
                     f"bearing the body home.")
    for t in titles:
        succ = t.get("successor_id")
        if not succ:
            continue
        is_player = _one(conn, "MATCH (c:Character {id: $id}) "
                               "RETURN 'Player' IN c.roles", {"id": succ})
        if is_player and is_player[0] and t.get("via") != "escheat":
            facts.append(f"{t['name']} passes to the lord, as heir.")
        elif t.get("via") == "escheat":
            facts.append(f"{t['name']} escheats to {tok(succ)}.")
        else:
            facts.append(f"{tok(succ)} holds {t['name']} now.")
    return facts


def _ensure_death_deed(conn, cid, ev, fort_id, at_minute, ctx):
    """Ensure the death deed (and any spouse's widowed deed) exists before
    witnesses and kin learn it in `on_death` (`death_engine.kill` calls
    `on_death` before `record_death` / `life_deeds.on_death`)."""
    try:
        from db import deeds, life_deeds
        did = deeds.death_id(cid)
        cause = (ev.get("template_key") or "")[len("death_"):]
        room_id = ev.get("room_id") or ""
        if not deeds.get(conn, did):
            if cause in deeds.DEATH_KINDS:
                succs = (ctx or {}).get("successions") or []
                heir_id = next((s.get("successor_id") for s in succs
                                if s.get("via") == "blood"
                                and s.get("successor_id")), "")
                rivals = [r[0] for r in _rows(
                    conn,
                    "MATCH (a:Character)-[:IS_RIVAL]-(b:Character {id: $v}) "
                    "RETURN DISTINCT a.id ORDER BY a.id", {"v": cid})]
                deeds.record_death(
                    conn, cid, cause,
                    killer_id=(ctx or {}).get("killer_id") or "",
                    place_id=room_id, minute=at_minute,
                    fort_id=fort_id or "", heir_id=heir_id,
                    victim_rivals=rivals)
            else:
                nk = life_deeds.natural_kind(cause) or "death_natural"
                deeds.record(
                    conn, nk, cid, roles={cid: "deceased"}, deed_id=did,
                    minute=at_minute, place_id=room_id,
                    fort_id=fort_id or "", crime_key="", teach_doers=False)
        for rel, kcid, _g in _kin_of(conn, cid):
            if rel == "spouse" and kcid and kcid != cid:
                wdid = f"deed_widowed_{deeds.h(kcid + '|' + cid)}"
                if not deeds.get(conn, wdid):
                    deeds.record(
                        conn, "widowed", kcid, roles={cid: "deceased"},
                        deed_id=wdid, minute=at_minute, place_id=room_id,
                        fort_id=fort_id or "", crime_key="",
                        teach_doers=False)
    except Exception as exc:
        print(f"[death] ensure death deed skipped: {exc}")


def _heir_was_there(conn, heir, ctx, fort_id):
    """Was the heir in the same place as the death (Epic A)? The same reading
    _send_death_word makes for an heir it need not write to."""
    try:
        from db import word
        death_loc = (ctx or {}).get("place_id") or fort_id
        row = _one(conn, "MATCH (p:Character {id: $p})-[:LOCATED_IN]->"
                         "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                   {"p": heir})
        heir_loc = row[0] if row else None
        if not (death_loc and heir_loc):
            return False
        a = word.place_of(conn, death_loc) or fort_id or death_loc
        b = word.place_of(conn, heir_loc) or heir_loc
        return bool(a and b and a == b)
    except Exception:
        return False


def _send_death_word(conn, cid, name, ev, det, fort_id, at_minute, ctx,
                     old_player_cid=None):
    """Notable deaths (the _news_minute gate) travel; so does any named
    soul's death under the lord's own roof — his household is told."""
    from db import deeds, word
    pid = _player(conn)
    if not pid or cid == pid:
        return None
    cause = (ev.get("template_key") or "")[len("death_"):]
    if old_player_cid:
        death_loc = (ctx or {}).get("place_id") or fort_id or ev.get("room_id")
        heir_row = _one(conn, "MATCH (p:Character {id: $p})-[:LOCATED_IN]->"
                              "(l:LocationNode) RETURN l.id ORDER BY l.id "
                              "LIMIT 1", {"p": pid})
        heir_loc = heir_row[0] if heir_row else None
        if (ctx or {}).get("party_turned_back") or cause == "road":
            if heir_loc and heir_loc == (ctx or {}).get("place_id"):
                return None
        else:
            death_place = (word.place_of(conn, death_loc)
                           or fort_id or death_loc)
            heir_place = ((word.place_of(conn, heir_loc)
                           if heir_loc else word.lord_place(conn, pid))
                          or heir_loc)
            if (death_place and heir_place and heir_place == death_place
                    and not word._lord_travelling(conn, pid)):
                return None
    notable = det.get("news_at") is not None or bool(old_player_cid)
    if not notable and not ctx.get("placeholder"):
        seat = word.seat_of(conn, pid)
        notable = bool(seat and word.place_of(conn, fort_id) == seat)
    if not notable:
        return None
    facts = _death_facts(conn, cid, det, cause=cause,
                         turned_back=bool(ctx.get("party_turned_back")))
    return word.send_word(conn, facts=facts, subjects=[cid],
                          origin_id=fort_id or ev.get("room_id")
                          or (ctx or {}).get("place_id"),
                          scope="auto", kind="death", ev_id=ev["id"],
                          at_minute=at_minute, room_id=ev.get("room_id"),
                          deed_id=deeds.death_id(cid))


def _death_witnesses(conn, de, ev, fort_id):
    """Record eyewitnesses who were in the death room."""
    from db import deeds
    from db.schedule_model import build_castle_pools, castle_room_target

    roster = de._load_roster(conn, fort_id)
    by_role, chambers = build_castle_pools(conn, fort_id)
    hour = (ev["abs_minute"] % 1440) // 60
    day_key = _date_cls.fromordinal(ev["abs_minute"] // 1440).isoformat()
    named = 0
    did = deeds.death_id(ev["subject_id"])
    for m in roster:
        if m["cid"] == ev["subject_id"]:
            continue
        room = castle_room_target(m["cid"], m["role_key"], hour, day_key,
                                  by_role, chambers, m["bed"], overrides={})
        if room != ev["room_id"]:
            continue
        deeds.learn(conn, m["cid"], did, "saw", ev["abs_minute"])
        if not m["is_placeholder"] and named < MAX_DEATH_WITNESS_MEMORIES:
            mem = "I was there when it happened. " + de.render_text(ev, "occurrence")
            de._witness_memory(conn, ev, m, mem)
            named += 1


def _news_minute(conn, cid, at_minute, fort_id, det):
    pid = _player(conn)
    if not pid:
        return None
    notable = bool(det.get("titles"))
    if not notable:
        notable = bool(_one(
            conn,
            "MATCH (p:Character {id: $p})-[:MARRIED_TO|IS_PARENT_OF|"
            "IS_CHILD_OF|WIDOW_OF]-(c:Character {id: $c}) RETURN c.id LIMIT 1",
            {"p": pid, "c": cid}))
    if not notable:
        try:
            from db.name_knowledge import knows_name
            notable = knows_name(conn, pid, cid)
        except Exception:
            notable = False
    if not notable:
        notable = bool(_one(conn, "MATCH (p:Character {id: $p})-[:HAS_MET]-"
                                  "(c:Character {id: $c}) RETURN c.id LIMIT 1",
                            {"p": pid, "c": cid}))
    if not notable:
        return None

    player_loc = _one(conn, "MATCH (p:Character {id: $p})-[:LOCATED_IN]->"
                            "(l:LocationNode) RETURN l.id", {"p": pid})
    player_loc = player_loc[0] if player_loc else None
    try:
        from db.household_generator import _fort_around
        player_fort = _fort_around(conn, pid)
    except Exception:
        player_fort = None
    if fort_id and player_fort and fort_id == player_fort:
        return at_minute + NEWS_SAME_FORT
    if _county_of(conn, fort_id) and \
            _county_of(conn, fort_id) == _county_of(conn, player_loc):
        return at_minute + NEWS_SAME_COUNTY
    return at_minute + NEWS_FAR


def _schedule_funeral(conn, de, ev, cid, name, at_minute, fort_id,
                      old_player_cid=None):
    """A funeral_beat next morning at nine, mourners staged by live_overrides.
    The player is NEVER in the mourners list (beats must not pin him)."""
    from db.schedule_model import build_castle_pools

    pid = _player(conn)
    kin = [(rel, k) for rel, k, _g in _kin_of(conn, cid)
           if k != pid or old_player_cid]
    chief = None
    for want in ("spouse", "child", "parent", "sibling"):
        chief = next((k for rel, k in kin if rel == want), None)
        if chief:
            break
    roster = de._load_roster(conn, fort_id)
    if not chief:
        chief = next((m["cid"] for m in roster if m["role_key"] == "steward"),
                     None)
    if not chief:
        lord = de._fort_lord(conn, fort_id)
        chief = lord["cid"] if lord and lord["cid"] != cid else None
    if not chief:
        return None
    chief_name = (_one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                       {"id": chief}) or ["someone"])[0]

    fort_cids = {m["cid"] for m in roster}
    mourners = [] if chief == pid else [chief]
    for _rel, k in kin:
        if k != pid and k in fort_cids and k not in mourners:
            mourners.append(k)
    for m in roster:
        if len(mourners) >= FUNERAL_MOURNER_CAP:
            break
        if m["rank"] in ("officer", "family") and m["cid"] not in mourners \
                and m["cid"] != cid and m["cid"] != pid:
            mourners.append(m["cid"])
    mourners = [m for m in mourners if m and m != pid][:FUNERAL_MOURNER_CAP]

    morning = ((_date_cls.fromordinal(at_minute // 1440) + timedelta(days=1))
               .toordinal() * 1440 + 9 * 60)
    pools = build_castle_pools(conn, fort_id)
    funeral_room_id = None
    burial_place, crypt_room_id, sexton_id = "churchyard", "", ""
    try:
        from db import bodies as _bodies, graves as _graves
        _bodies.configure(conn)
        _lrow = _one(
            conn,
            "MATCH (c:Character {id: $c})-[r:LIES_IN]->(loc:LocationNode) "
            "RETURN coalesce(r.state, ''), loc.id ORDER BY loc.id LIMIT 1",
            {"c": cid},
        )
        if _lrow and _lrow[0] == "bier" and _lrow[1]:
            funeral_room_id = _lrow[1]
        else:
            funeral_room_id = _bodies.chapel_room(conn, fort_id)
            if not funeral_room_id:
                _by_role = pools[0] if isinstance(pools, tuple) else pools
                _cpool = (_by_role.get("grounds_chapel") or _by_role.get("sanctuary")
                          or _by_role.get("chapel") or [])
                if _cpool:
                    funeral_room_id = _cpool[0]
        if _bodies._is_noble_of_house(conn, cid):
            burial_place = "crypt"
            crypt_room_id = _graves.crypt_room_of(conn, fort_id) or ""
        sexton_id = _graves.sexton_of(conn, fort_id) or ""
        if sexton_id and sexton_id not in mourners and sexton_id not in (cid, pid) and len(mourners) < FUNERAL_MOURNER_CAP:
            mourners.append(sexton_id)
    except Exception:
        funeral_room_id = None
    fev_id = de._create_beat_event(
        conn, fort_id, f"evf_{ev['id']}_funeral_beat", "funeral_beat",
        {"cid": cid, "name": name}, {"cid": chief, "name": chief_name},
        _date_cls.fromordinal(morning // 1440), pools, at_abs=morning,
        room_id=funeral_room_id)
    if not fev_id:
        return None
    fev = _load_event(conn, fev_id)
    if fev and not fev["detail_obj"].get("mourners"):
        fev["detail_obj"]["mourners"] = mourners
        fev["detail_obj"]["burial_place"] = burial_place
        if crypt_room_id:
            fev["detail_obj"]["crypt_room_id"] = crypt_room_id
        if sexton_id:
            fev["detail_obj"]["sexton_id"] = sexton_id
        # The dead's own faith decides the rite: burial, pyre or the sky
        # (render_text overlays the funeral text per detail.rite).
        try:
            from db import religion as _religion
            from db import religion_catalog as _cat
            _rid, _ = _religion.religion_of(conn, cid)
            if _rid:
                fev["detail_obj"]["rite"] = _cat.get(_rid)["funeral_rite"]
        except Exception:
            pass
        de._save_detail(conn, fev)
    return fev_id


def stage_funeral_for_beat(conn, ev, now_min=None) -> str | None:
    """Stage the deceased's bier in the funeral room while preserving morning-after funeral deeds."""
    if not conn or not isinstance(ev, dict) or not ev.get("subject_id"):
        return None
    from db import graves as _graves
    room_id = _graves.stage_funeral_bier(conn, str(ev["subject_id"]), str(ev.get("room_id") or ev.get("fort_id") or ""), int(now_min if now_min is not None else (ev.get("abs_minute") or 0)))
    if room_id and room_id != ev.get("room_id"):
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.room_id = $r", {"id": str(ev["id"]), "r": room_id})
        ev["room_id"] = room_id
    return room_id


# ---------------------------------------------------------------------------
# The news — delivered on the tick path; journal + banner, name-masked.
# ---------------------------------------------------------------------------

def _journal(conn, pid, summary, about_id=None, loc_id=None, dedup_key=None):
    """player_api._write_player_memory without the module-global config —
    news must land from probes and ticks alike."""
    import uuid as _uuid
    mid = (f"mem_j_{pid}_{dedup_key}" if dedup_key else f"mem_{_uuid.uuid4()}")
    if dedup_key and _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id",
                          {"id": mid}):
        return
    g = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
        "memory_type: 'journal', current_date: $d, current_time: $t, "
        "importance: 3, emotional_resonance: 2, moments: '', deed_id: ''})",
        {"id": mid, "s": summary,
         "d": g[0] if g else _date_cls(1066, 1, 1),
         "t": (g[1] if g and g[1] is not None else 480)})
    conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                 "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": pid, "m": mid})
    if loc_id:
        conn.execute("MATCH (m:MemoryNode {id: $m}), (l:LocationNode {id: $l}) "
                     "CREATE (m)-[:OCCURRED_AT]->(l)", {"m": mid, "l": loc_id})
    if about_id:
        conn.execute("MATCH (m:MemoryNode {id: $m}), (a:Character {id: $a}) "
                     "CREATE (m)-[:ABOUT_CHARACTER]->(a)",
                     {"m": mid, "a": about_id})


def _known_name(conn, pid, cid, fallback_roles=None):
    try:
        from db.name_knowledge import knows_name, perceived_npc
        if knows_name(conn, pid, cid):
            row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                       {"id": cid})
            if row:
                return row[0], True
        roles = fallback_roles
        if roles is None:
            row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                       {"id": cid})
            roles = list(row[0] or []) if row else []
        # In-sentence prose ("word reaches you of a peasant") — lowercase.
        return perceived_npc(conn, pid, cid, "someone", roles=roles,
                             known=False)["name"].lower(), False
    except Exception:
        return "someone", False


def world_news_for_player(conn, now_min=None):
    """Matured death news the lord has not heard — and that the word door
    (db/word.py) does not yet carry. Since 2026-09-23 on_death hands every
    new death to the door itself; this pass only catches the news a world
    saved before then still holds, and hands it over too.

    Returns NO lines, ever: news is not a banner. It reaches the lord by a
    servant's mouth or by the post, and the pin and the journal are written
    when it does (the door's delivery), not here."""
    from db import drama_engine as de
    from db import word

    pid = _player(conn)
    if not pid:
        return []
    now = now_min if now_min is not None else de.now_abs(conn)
    horizon = _date_cls.fromordinal(max(1, now // 1440)) - \
        timedelta(days=NEWS_LOOKBACK_DAYS)
    for row in _rows(
            conn,
            "MATCH (e:EventNode) WHERE e.type = 'drama_beat' "
            "AND e.template_key STARTS WITH 'death_' "
            "AND e.created_date >= $h "
            "RETURN e.id, e.subject_id, e.detail, e.template_key, "
            "e.fort_id, e.room_id, e.abs_minute",
            {"h": horizon}):
        ev_id, cid, detail, tkey, fort_id, room_id, abs_min = row
        try:
            det = json.loads(detail) if detail else {}
        except (TypeError, ValueError):
            det = {}
        if isinstance(det.get("word"), dict):
            continue                      # the door has it already
        news_at = det.get("news_at")
        if news_at is None or news_at > now:
            continue
        from db import deeds
        did = deeds.death_id(cid)
        if deeds.via_of(conn, pid, did):
            continue
        facts = _death_facts(conn, cid, det,
                             cause=(tkey or "")[len("death_"):])
        word.send_word(conn, facts=facts, subjects=[cid],
                       origin_id=fort_id or room_id, scope="auto",
                       kind="death", ev_id=ev_id,
                       at_minute=int(abs_min or now), deed_id=did)
    return []


# ---------------------------------------------------------------------------
# Player-facing stubs the later milestones fill in.
# ---------------------------------------------------------------------------

_FORESHADOW = {
    1: "You feel your years on the stairs now, and pause at the landing "
       "as if admiring the view.",
    2: "You wake tired, however long you sleep. You have begun saying "
       "things twice.",
}


def foreshadow_player(conn, pid, stage):
    line = _FORESHADOW.get(int(stage))
    if line:
        _journal(conn, pid, line, dedup_key=f"you_feel_your_years_{int(stage)}")


_CAUSE_TEXT = {
    "old_age": "The years took you in the night, gently, like a candle "
               "pinched between finger and thumb.",
    "illness": "The fever won. The room smelled of tallow and vinegar, "
               "and then of nothing at all.",
    "duel": "Steel found you, and honor was small comfort.",
    "road": "The road took you, as it takes so many.",
    "childbirth": "You gave a life and paid your own.",
    "heresy": "You would not recant, and the fire did not ask twice.",
    "sacrifice": "The old gods were owed, and you were the payment.",
    "war": "You fell far from home, under someone else's banner.",
    # Epic A: deaths the player can now die and play on from.
    "slain": "A blade found you, and the world went on without you.",
    "execution": "The rope was the last thing you knew.",
    # Epic C8 (Opus text): a lord put off his seat, not killed - the end of his reign, not his life
    "deposed": "They took the seat from under you, and the hall that had risen for you stayed seated.",
}


def epitaph(conn, cid, cause, at_minute, title_names=None):
    """The dead lord's lines for the succession screen (Epic A) - the same
    words the game-over screen uses, read after the death has committed (the
    titles have already passed, so the caller names them)."""
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.dob",
               {"id": cid})
    name, dob = (row[0], row[1]) if row else ("", None)
    died = _date_cls.fromordinal(max(1, int(at_minute or 0) // 1440))
    age = None
    if dob:
        age = died.year - dob.year - ((died.month, died.day) < (dob.month, dob.day))
    return {
        "name": name,
        "cause_text": _CAUSE_TEXT.get(cause, "Death found you."),
        "born": str(dob) if dob else "",
        "died": str(died),
        "age": age,
        "titles": list(title_names or []),
    }


def trigger_game_over(conn, cause, at_minute, title_names=None):
    """The player is dead: freeze the flag and payload on GameState. The
    endpoint guards read it; the client draws the black screen. The world
    itself is left exactly as it stood — the DB is the save, and the record
    of a life deserves to be readable under the epitaph."""
    from db.death_engine import ensure_schema
    ensure_schema(conn)
    if game_over_payload(conn) is not None:
        return True  # already fallen; never overwrite the first epitaph
    prow = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                      "RETURN c.id, c.name, c.dob ORDER BY c.id LIMIT 1")
    if not prow:
        return False
    pid, name, dob = prow
    died = _date_cls.fromordinal(max(1, at_minute // 1440))
    age = None
    if dob:
        age = died.year - dob.year - ((died.month, died.day) < (dob.month, dob.day))
    titles = (list(title_names) if title_names is not None else [r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN t.name ORDER BY t.id", {"id": pid})])
    payload = {
        "name": name,
        "cause": cause,
        "cause_text": _CAUSE_TEXT.get(cause, "Death found you."),
        "born": str(dob) if dob else "",
        "died": str(died),
        "age": age,
        "titles": titles,
        "epitaph": "Your story ends here.",
    }
    conn.execute("MATCH (g:GameState) SET g.game_over = true, "
                 "g.game_over_payload = $p", {"p": json.dumps(payload)})
    print(f"[death] GAME OVER: {name}, {cause}, aged {age}")
    return True


def game_over_payload(conn):
    """The frozen epitaph, or None while the player lives (also None on
    worlds that predate the column — fail-open to a living game)."""
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN "
                         "coalesce(g.game_over, false), g.game_over_payload")
    except Exception:
        return None
    if not row or not row[0]:
        return None
    try:
        return json.loads(row[1]) if row[1] else {"epitaph": "Your story ends here."}
    except (TypeError, ValueError):
        return {"epitaph": "Your story ends here."}
