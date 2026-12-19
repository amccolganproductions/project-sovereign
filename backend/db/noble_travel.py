"""NPC noble travel — the roads carry more than the player (travel epic M4).

Once per game day a decider scans every landed ruler and rolls a small,
deterministic chance of a journey: to their liege's court, a vassal's keep,
or kin. Trips are ledger rows on the same v2 journey system the player rides
— auto=True, so overnight stops and road events resolve themselves with the
steward's policy — and the party genuinely vanishes from its home roster
until it returns. Arrivals become guest residencies (a reserved guest
chamber, a place in the destination's castle life); returns put everyone
back exactly where they slept before. Placeholder-first: nobody is enriched
by travelling. The LLM only enters if the player crosses them on the road.
"""
import datetime
import json
import zlib

from db import pass_memo
from db.rider_fog import public_at_mint as _public_at_mint
from db.travel_model import (
    TIER_BY_TITLE,
    build_itinerary,
    duchy_of,
    kingdom_of,
    realm_stance,
    season_key,
)

BASE_CHANCE = 80              # per 10,000 per day  (≈ one trip per 4 months)
SEASONAL_CHANCE = 600         # first week of a season: the court beckons
MAX_DEPARTURES_PER_DAY = 2
MAX_ACTIVE_TRIPS = 6
STAY_DAYS = (2, 5)            # guests linger 2-5 days
CROSSING_RADIUS = 10.0        # overworld units — close enough to hail
# guards, knights, companions a travelling noble brings, by numeric tier.
NPC_RETINUE = {2: (3, 0, 1), 3: (5, 1, 2), 4: (8, 2, 3), 5: (12, 3, 4)}
DEST_WEIGHTS = [("visit_liege", 35), ("visit_vassal", 22), ("visit_kin", 28),
                ("errand", 15)]
ERRAND_CAND_CAP = 12          # ranked places offered to an errand pick

_conn = None
_engine = None


def configure(conn, route_engine):
    global _conn, _engine
    _conn = conn
    _engine = route_engine
    if conn is None or conn.__dict__.get("_sov_ddl_noble_travel"):
        return
    # visit_state: the visits epic's facts ledger - its OWN column, because
    # guests.save_state would clobber a key it does not know (visits.py).
    from db import outfit_store
    ok = True
    for col in ("noble_visits", "npc_travel_state", "visit_state"):
        if not outfit_store.has_column(conn, "GameState", col):
            try:
                conn.execute(f"ALTER TABLE GameState ADD {col} STRING DEFAULT ''")
            except Exception as exc:
                msg = str(exc).lower()
                if "already exists" not in msg and "already has property" not in msg:
                    ok = False
    if ok:
        conn.__dict__["_sov_ddl_noble_travel"] = True


def _crc(s):
    return zlib.crc32(s.encode("utf-8")) & 0xFFFFFFFF


def _one(q, params=None):
    r = _conn.execute(q, params or {})
    return r.get_next() if r.has_next() else None


def _rows(q, params=None):
    r = _conn.execute(q, params or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


# ---------------------------------------------------------------------------
# Ledger state on GameState
# ---------------------------------------------------------------------------

def _load_visits():
    row = _one("MATCH (g:GameState) RETURN g.noble_visits")
    try:
        return json.loads(row[0]) if row and row[0] else []
    except (TypeError, ValueError):
        return []


def _save_visits(visits):
    _conn.execute("MATCH (g:GameState) SET g.noble_visits = $v",
                  {"v": json.dumps(visits)})


def _load_state():
    row = _one("MATCH (g:GameState) RETURN g.npc_travel_state")
    try:
        return json.loads(row[0]) if row and row[0] else {}
    except (TypeError, ValueError):
        return {}


def _save_state(st):
    _conn.execute("MATCH (g:GameState) SET g.npc_travel_state = $v",
                  {"v": json.dumps(st)})


def _cursor_day():
    try:
        return int(_load_state().get("day", 0))
    except (TypeError, ValueError):
        return 0


def _set_cursor_day(day_ord):
    st = _load_state()
    st["day"] = int(day_ord)
    _save_state(st)


# ---------------------------------------------------------------------------
# The road shared (travel epic M6): a departing guest asks the player along
# ---------------------------------------------------------------------------

INVITE_CHANCE = 45   # per 100: a departing guest asks the player's company


def pending_invite():
    return _load_state().get("invite")


def set_invite(inv):
    st = _load_state()
    st["invite"] = inv
    _save_state(st)


def clear_invite():
    st = _load_state()
    st.pop("invite", None)
    _save_state(st)


def _maybe_invite_player(v, today_ord, events):
    """A guest whose stay ends may ask the player's company on the road
    home (travel epic M6). Fires only when the player is AT the fort the
    guest is leaving, has no plan of their own standing, and the day's
    dice say the guest is so minded. The ask comes in person — the guest
    seeks the player out — and stands until their (postponed) departure;
    silence is a refusal."""
    try:
        if pending_invite():
            return False
        if _crc(f"ride_invite|{v['leader']}|{today_ord}") % 100 >= INVITE_CHANCE:
            return False
        prow = _one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
        if not prow:
            return False
        pid = prow[0]
        import travel_api
        from db import post_engine
        if travel_api._load_pending() is not None:
            return False
        if travel_api._travelling_party(pid) is not None:
            return False
        if post_engine.place_of_char(_conn, pid) != v["dest"]:
            return False   # the player is not under this roof
        home_name = _name_of_loc(v["home"])
        # NO CANNED VOICE: the ask used to carry a fixed line. A visit's guest
        # asks inside the farewell parley (visits.ride_with, a chip); this
        # older path (a guest of the random decider) walks up with no line and
        # the opener is the model's, told only the fact of the moment.
        set_invite({"leader": v["leader"], "name": v.get("name") or "A noble",
                    "home": v["home"], "home_name": home_name,
                    "from_fort": v["dest"], "asked_day": today_ord,
                    "depart_day": today_ord + 1})
        # In person: the guest walks the keep to find you and speak it.
        try:
            from db import idle_engine as ie
            from db import drama_engine as de
            import tick_engine
            locations = tick_engine._get_locations()
            roster = de._load_roster(_conn, v["dest"])
            m = next((x for x in roster if x["cid"] == v["leader"]), None)
            if m:
                now_min = de.now_abs(_conn)
                if locations.get(v["leader"]) is None:
                    locations[v["leader"]] = ie._schedule_room(
                        _conn, v["dest"], v["leader"], m, now_min)
                with ie._PUMP_LOCK:
                    ie._begin_search(
                        _conn, v["dest"], v["leader"], m["name"],
                        {"is_player": True, "name": "the lord"},
                        {"opening": None,
                         "why": "your stay ends tomorrow and you would ask the lord to ride "
                                "home with you"},
                        locations, roster, pid, events, now_min)
        except Exception as exc:
            print(f"[npc-travel] invite approach skipped: {exc}")
        # No toast (2026-09-23): the guest comes to ask in person (above).
        return True
    except Exception as exc:
        print(f"[npc-travel] invite skipped: {exc}")
        return False


def _resolve_invite_silence(inv, events):
    """Unanswered by their departure = a refusal, quietly taken."""
    try:
        prow = _one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
        if prow:
            from db import drama_engine as de
            de._bump_edge(_conn, inv["leader"], prow[0], "OPINION_OF", -4)
        # No toast (2026-09-23): the slight is on the guest's regard, where
        # it will show; nobody announces it.
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Who rules, where they sit, who they'd visit
# ---------------------------------------------------------------------------

def _rulers():
    """[(cid, name, numeric_tier)] for every landed non-player ruler."""
    return _rulers_all()


def _ruler_ids():
    """Who counts as a ruler for the letter-first rule (D1): a probe narrows
    `_rulers()` to the souls that roll today, but a HOST is still a ruler."""
    return {r[0] for r in _rulers_all()}


def _rulers_query(conn):
    best = {}
    res = conn.execute(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE t.tier IN ['Count', 'Duke', 'King', 'Emperor'] "
        "AND NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, t.tier")
    while res.has_next():
        cid, name, tier_s = res.get_next()
        t = TIER_BY_TITLE.get(tier_s, 1)
        if cid not in best or best[cid][2] < t:
            best[cid] = (cid, name, t)
    return tuple(best.values())


@pass_memo.snapshot("nt.rulers", r"HOLDS_TITLE|\btier\b|\broles\b|is_dead|\.name\b")
def _rulers_snap(conn):
    return _rulers_query(conn)


def _rulers_all():
    snap = _rulers_snap(_conn)
    return list(snap if snap is not None else _rulers_query(_conn))


def _fort_of(cid):
    try:
        from db.household_generator import _fort_around
        return _fort_around(_conn, cid)
    except Exception:
        return None


def _liege_of(cid):
    from db import lieges
    lg = lieges.liege_of(_conn, cid)
    if not lg:
        return None
    return _one("MATCH (c:Character {id: $id}) RETURN c.id, c.name", {"id": lg})


def _vassals_of(cid):
    return _rows(
        "MATCH (vt:TitleNode)-[:DE_FACTO_VASSAL_OF]->(mt:TitleNode)"
        "<-[:HOLDS_TITLE]-(me:Character {id: $id}), "
        "(vc:Character)-[:HOLDS_TITLE]->(vt) "
        "WHERE coalesce(vc.is_dead, false) = false "
        "RETURN DISTINCT vc.id, vc.name ORDER BY vc.id", {"id": cid})


def _kin_of(cid):
    from db import kin
    g = kin.graph(_conn)
    if g is not None:
        ids = (set(g.mar.get(cid, ()))
               | set(g.pc.get(cid, ())) | set(g.pp.get(cid, ()))
               | set(g.cc.get(cid, ())) | set(g.cp.get(cid, ()))) - g.dead
        if not ids:
            return []
        return _rows(
            "MATCH (k:Character) WHERE k.id IN $ids RETURN k.id, k.name ORDER BY k.id",
            {"ids": sorted(ids)})
    return _rows(
        "MATCH (p:Character {id: $id})-[:MARRIED_TO|IS_PARENT_OF|IS_CHILD_OF]-(k:Character) "
        "WHERE coalesce(k.is_dead, false) = false "
        "RETURN DISTINCT k.id, k.name ORDER BY k.id", {"id": cid})


def destination_candidates(cid, home_fort, cap=ERRAND_CAND_CAP):
    """Geography sense (travel epic M7): the ranked places a noble might
    ride to on business of their own — settlements, villages and forts of
    their OWN DUCHY first, then their kingdom, then further afield. Deduped,
    capped, deterministic. This is also the compact list the idle engine
    hands its travel intent when NPC trips become LLM-decided."""
    if _engine is None or not home_fort:
        return []
    cache_d, cache_k = {}, {}
    my_duchy = duchy_of(_engine, home_fort, cache_d)
    my_kingdom = kingdom_of(_engine, home_fort, cache_k)
    ranked = []
    for loc_id, loc in _engine.locations.items():
        if loc.get("type") not in ("Settlement", "Village", "Fortification"):
            continue
        if loc_id == home_fort:
            continue
        ring = 2
        if my_duchy and duchy_of(_engine, loc_id, cache_d) == my_duchy:
            ring = 0
        elif my_kingdom and kingdom_of(_engine, loc_id, cache_k) == my_kingdom:
            ring = 1
        ranked.append((ring, str(loc.get("name") or loc_id), loc_id))
    ranked.sort()
    return [{"id": lid, "name": nm, "ring": ring}
            for ring, nm, lid in ranked[:cap]]


def _pick_destination(cid, day_ord, home_fort, forced=None, skip=(), seats_only=False):
    """(dest_cid, dest_name, dest_fort, reason) or None. Falls through the
    weighted pick to whatever actually exists and lives somewhere else.
    The 'errand' branch has no host — dest_cid comes back None and the
    trip simply goes to a PLACE (market, shrine, a village of their own).
    `skip`: souls already tried today and refused (a retry picks another);
    `seats_only`: a retry wants another RULER to write to, never an errand."""
    order = []
    if forced:
        order.append(forced)
    else:
        total = sum(w for _, w in DEST_WEIGHTS)
        roll = _crc(f"npc_dest|{cid}|{day_ord}") % total
        first = DEST_WEIGHTS[-1][0]
        for reason, w in DEST_WEIGHTS:
            roll -= w
            if roll < 0:
                first = reason
                break
        order.append(first)
    for reason, _w in DEST_WEIGHTS:
        if reason not in order:
            order.append(reason)

    for reason in order:
        cands = []
        if reason == "visit_liege":
            lg = _liege_of(cid)
            if lg:
                cands = [lg]
        elif reason == "visit_vassal":
            cands = _vassals_of(cid)
        elif reason == "errand":
            if seats_only:
                continue
            spots = destination_candidates(cid, home_fort)
            if spots:
                s = spots[_crc(f"npc_dest_pick|{cid}|{day_ord}|errand")
                          % len(spots)]
                return None, s["name"], s["id"], "errand"
            continue
        else:
            cands = _kin_of(cid)
        if skip:
            cands = [c for c in cands if c[0] not in skip]
        if not cands:
            continue
        pick = cands[_crc(f"npc_dest_pick|{cid}|{day_ord}|{reason}") % len(cands)]
        fort = _fort_of(pick[0])
        if fort and fort != home_fort:
            return pick[0], pick[1], fort, reason
    return None


def _fort_roster(fort_id):
    # The same shared walk travel_api._fort_roster makes, on THIS module's
    # connection (travel_api's own is only bound once the server has booted).
    from db.roster import fort_roster
    return [(r["id"], r["name"], r["roles"], r["is_placeholder"])
            for r in fort_roster(_conn, fort_id, deep=True)]


def _retinue(leader, fort_id, tier, trip_id):
    """Real cids off the home roster, deterministically — whatever the keep
    actually has. Thin garrisons ride thin."""
    import travel_api
    g_cap, k_cap, c_cap = NPC_RETINUE.get(max(2, min(5, tier)), (3, 0, 1))
    # Never a soul who is someone else's guest in this keep (a lodged visitor is
    # not the leader's household), nor one with a visit of his own (he would be
    # in two places), nor the player.
    skip = set()
    try:
        from db import guests as _g_rt, visits as _v_rt
        skip |= set(_g_rt.lodged_at(_conn, fort_id))
        skip |= set(_v_rt.live_cids(_conn))
    except Exception as exc:
        print(f"[npc-travel] retinue skip set unread: {exc}")
    _full_fort = _fort_roster(fort_id)
    try:
        from db.sleep_assign import _infants_among
        skip |= _infants_among(_conn, [r[0] for r in _full_fort])
    except Exception:
        pass
    roster = [r for r in _full_fort
              if r[0] != leader and r[0] not in skip
              and "Player" not in (r[2] or [])]
    guards = [r[0] for r in travel_api._guards_of(roster)]
    guards = sorted(guards, key=lambda c: _crc(f"{c}|{trip_id}"))[:g_cap]
    rest = [r for r in roster if r[0] not in guards]
    knights = [r[0] for r in rest
               if any("knight" in str(x).lower() for x in (r[2] or []))]
    knights = sorted(knights, key=lambda c: _crc(f"{c}|{trip_id}|k"))[:k_cap]
    others = [r[0] for r in rest if r[0] not in knights]
    comps = sorted(others, key=lambda c: _crc(f"{c}|{trip_id}|c"))[:c_cap]
    return guards, knights + comps


def _invite_companions(cid, comps, trip_id):
    """Invitations, not orders (travel epic M6): the noble's NOTABLE
    companions are asked — offscreen, the summons understudy answers
    for them (the same regard-weighted brain the lane uses); the
    placeholder household simply obeys."""
    try:
        from db import idle_engine as ie
        named = set()
        if comps:
            named = {r[0] for r in _rows(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND coalesce(c.is_placeholder, false) = false "
                "RETURN c.id", {"ids": comps})}
        kept = []
        for cc in comps:
            if cc not in named:
                kept.append(cc)
                continue
            relations = {
                "opinion": ie._rel_score(_conn, cc, cid, "OPINION_OF"),
                "trust": ie._rel_score(_conn, cc, cid, "TRUST_OF"),
                "fear": ie._rel_score(_conn, cc, cid, "FEAR_OF")}
            if ie.summons_answer(relations, cc, f"{trip_id}|ride"):
                kept.append(cc)
        return kept
    except Exception as exc:
        print(f"[npc-travel] retinue invitations skipped: {exc}")
        return comps


def _locs_of(cids):
    ids = list(cids)
    out = {c: None for c in ids}
    qids = sorted({c for c in ids if c})
    if qids:
        for cid, lid in _rows(
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE c.id IN $ids RETURN c.id, l.id ORDER BY c.id, l.id", {"ids": qids}):
            if out.get(cid) is None:
                out[cid] = lid
    return out


# ---------------------------------------------------------------------------
# Trip construction (shared by outbound and return)
# ---------------------------------------------------------------------------

def _build_trip(leader, name, tier, source, dest, kind, trip_id, party, visit):
    route = _engine.get_route_between(source, dest, mode="mounted")
    if not route.get("success"):
        return None
    g_time = 0
    g_date = None
    row = _one("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if row:
        g_date, g_time = row[0], row[1] or 0
    itinerary = build_itinerary(_engine, route, "horse", g_time)
    if itinerary is None or itinerary["riding_minutes"] <= 60:
        return None
    # A lord rides his own toll houses free; every other one he pays, and
    # the coin reaches that county's treasury (travel_events, auto_policy).
    from db import tolls as _tolls
    _tolls.mark_own(_conn, itinerary.get("tolls"), leader)

    season = season_key(g_date)
    my_realm = kingdom_of(_engine, source, {})
    borders = []
    for b in itinerary["borders"]:
        stance = realm_stance(my_realm, b["to_realm"], season) if my_realm else "open"
        if tier >= 4:
            stance = "open"
        borders.append({**b, "stance": stance})

    try:
        from db import infant_care as _ic_nt
        for _dm in [leader] + list(party.get("companions") or []) + list(party.get("guards") or []):
            if _ic_nt.carried_by(_conn, _dm):
                _ic_nt.settle_carried(_conn, _dm, reason="travel")
    except Exception:
        pass
    size = 1 + len(party.get("companions") or []) + len(party.get("guards") or [])
    days = max(1, len(itinerary["legs"]))
    return {
        "char_id": leader,
        "char_name": name,
        "from": source,
        "to": dest,
        "path": itinerary["path"],
        "minutes_total": itinerary["riding_minutes"],
        "minutes_done": 0,
        "is_player": False,
        "v": 2,
        "kind": kind,
        # May the lord's map show this ride's road (db/rider_fog.py)? A
        # lord's visit is public knowledge; the post and a war host are not.
        "public": _public_at_mint(kind),
        "trip_id": trip_id,
        "mode": "horse",
        "tier": tier,
        "party": {**party, "wounded": list(party.get("wounded") or []),
                  "carriage": False},
        "provisions": size * days,
        "provision_cap": size * 6,
        "itinerary": itinerary["legs"],
        "borders": borders,
        "tolls": itinerary.get("tolls") or [],
        "leg_index": 0,
        "state": "riding",
        "auto": True,
        "pending_event": None,
        "delay_min": 0,
        "resolved": [],
        "visit": visit,
    }


# ---------------------------------------------------------------------------
# The daily pass: departures out, departures home
# ---------------------------------------------------------------------------

_PURPOSE_OF = {"visit_liege": "homage", "visit_vassal": "counsel",
               "visit_kin": "kin"}


def _is_player_keep(dest_cid, dest_fort):
    """True when the pick would end under the PLAYER's roof (he is the host,
    or the host's fort is his seat). Those are never ridden to without a
    letter (D1); visits.npc_propose_to_lord is the one lane that writes to him."""
    try:
        from db import guests as _g, visits as _v
        pid = _v.player_id(_conn)
        if not pid:
            return False
        if dest_cid == pid:
            return True
        mine = _v.host_fort_of(_conn, pid)
        if not mine or not dest_fort:
            return False
        return (_g._normalize_fort(_conn, dest_fort) or dest_fort) == mine
    except Exception as exc:
        print(f"[npc-travel] player-keep check skipped: {exc}")
        return True        # when in doubt nobody rides to him unannounced


def _hand_to_letters(cid, dest_cid, reason, today_ord):
    """A ruler's pick of another ruler's seat becomes a visit PROPOSAL: a
    correspondence instrument and a visits.py record (correspondence.
    propose_visit), under that lane's own weekly budget. Returns True when a
    proposal went out; the ruler does not depart today either way."""
    try:
        from db import correspondence
        got = correspondence.propose_visit(
            _conn, cid, dest_cid, _PURPOSE_OF.get(reason, "kin"), today_ord,
            why=reason)
        return bool(got)
    except Exception as exc:
        print(f"[npc-travel] visit proposal for {cid} skipped: {exc}")
        return False


PICK_RETRIES = 4              # other seats a ruler turns to the same day when the first is refused


def _write_to_another(cid, home, refused_cid, today_ord, ruler_ids):
    """The pick's visit could not be written (the host is in the field, a visit
    between the pair is recent, an overlap): a ruler who meant to travel does not
    sit at home for the day, he thinks of another liege, vassal or kinsman and
    writes to HIM. Road-traffic sim 11-05 (90 days, same world+seed): of 47 ruler
    picks only 22 became a proposal - 14 hosts were in the field, 7 had a recent
    visit - and the lost picks were the whole gap to the base commit's trips. The
    refused soul is not tried again today; errands and non-ruler kin are never the
    fallback (those leave at once, by the old road)."""
    tried = {refused_cid}
    for _ in range(PICK_RETRIES):
        d = _pick_destination(cid, today_ord, home, skip=tried, seats_only=True)
        if not d:
            return False
        d_cid, _n, d_fort, d_reason = d
        tried.add(d_cid)
        if d_cid not in ruler_ids or _is_player_keep(d_cid, d_fort):
            continue                      # not a ruler's seat to write to (kin of no seat, or the player)
        if _hand_to_letters(cid, d_cid, d_reason, today_ord):
            return True
    return False


UNANNOUNCED_SHARE = 0.2       # of the letter-first picks (ruler -> a ruler's seat, or the player's) that ride at once. Road-traffic sim 11-05 (90 days, same world+seed, road_traffic.py): the base commit put 58 noble trips on the road (58 arrivals); at 0.2 the head puts 41 (-29%, 43 arrivals -26%); at 0.3 it put 43 (-26%, 45 arrivals): +2 trips is inside the noise, so it stays 0.2 (visits2_probe pins it). The gap was the letter-first picks that failed plan_visit (about half: hosts in the field, a recent visit), not this share; closed by _write_to_another, the errand fallback and correspondence.CLOSE_RECENT_DAYS (head 11-05: 58 trips out, 55 arrivals, 105 carries vs base 58/58/112).


def _unannounced_roll(cid, today_ord):
    """Keyed die: does this pick ride without a letter first?"""
    return _crc(f"npc_unannounced|{cid}|{today_ord}") % 10000 < int(UNANNOUNCED_SHARE * 10000)


def _ride_unannounced(cid, dest_cid, reason, today_ord):
    """visits.ride_unannounced (the visit record and its immediate start). True
    when a party was sent."""
    try:
        from db import visits
        return bool(visits.ride_unannounced(_conn, cid, dest_cid, reason, today_ord))
    except Exception as exc:
        print(f"[npc-travel] unannounced ride for {cid} skipped: {exc}")
        return False


def _siege_at(conn, loc, day_ord=None):
    try:
        from db import conditions as _c
        return _c.besieged_at_safe(conn, loc, day_ord)
    except Exception: return None

def _crosses_siege(conn, src, dst, day_ord=None):
    try:
        from db import conditions as _c
        return _c.crosses_siege(conn, src, dst, day_ord)
    except Exception: return False

def _halt_outside_siege(conn, j, v, fort, today_ord, *, is_return=False):
    """Halt an incoming NPC arrival bound into a besieged enclosure at war_leaguer.outside_place."""
    c = conn or _conn
    from db import war_leaguer as _wl
    from db.journey_runtime import party_cids
    halt = (_wl.outside_place(c, fort) if fort else None) or (
        j.get("from") if j.get("from") and not _siege_at(c, j.get("from"), today_ord) else None)
    if not halt: return False
    cids = list(party_cids(j))
    for cid in cids:
        c.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": cid})
        c.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": halt})
    _pop_live_locs(cids)
    if is_return and v and v.get("dest") and v.get("dest") != v.get("home") and c is not None:
        try:
            from db import noble_lodging
            noble_lodging.return_lent_rooms(c, v.get("leader"))
            noble_lodging.release_visit_beds(c, _train_tag(v))
        except Exception: pass
    elif not is_return and v and v.get("visit_id"):
        try:
            from db import visits as _vh
            vv = _vh._load(c, v["visit_id"])
            if vv and vv.get("state") not in _vh.TERMINAL: _vh._terminal(c, vv, "broken", "besieged")
        except Exception: pass
    if v and v.get("reason") != "seek_service" and v.get("leader") and c is not None:
        hv = {**v, "dest": halt, "reason": "siege_halt", "halted_for": fort or "",
              "arrive_day": int(today_ord), "depart_day": int(today_ord) + 1}
        hv.pop("visit_id", None)
        try:
            r = c.execute("MATCH (g:GameState) RETURN g.noble_visits")
            raw = r.get_next()[0] if r.has_next() else ""
            vs = [x for x in (json.loads(raw) if raw else []) if x.get("leader") != hv["leader"]] + [hv]
            c.execute("MATCH (g:GameState) SET g.noble_visits = $v", {"v": json.dumps(vs)})
        except Exception as exc: print(f"[npc-travel] siege_halt row save skipped: {exc}")
    return True


def daily_pass(today_ord, events):
    """Run once per game day (cursor-guarded, restart-proof)."""
    if _conn is None or _engine is None:
        return
    if _cursor_day() >= today_ord:
        return
    _set_cursor_day(today_ord)
    import tick_engine
    from db.journey_runtime import travelling_cids

    journeys = tick_engine._load_journeys(hydrate=False)
    away = travelling_cids(journeys)
    # A mission's road (an officer on an errand: Realm Statecraft 2.2) is the
    # council's business, not a noble's visit: it never counts against
    # MAX_ACTIVE_TRIPS.
    # A seeker's one-way ride (macro-economy M1b) is no noble's visit either: it neither fills the
    # visits' trip cap nor is held back by it (seekers.DEPARTURES_PER_DAY is its own, separate cap).
    active_npc = sum(1 for j in journeys
                     if j.get("v") == 2 and str(j.get("kind", "")).startswith("npc_")
                     and not _mission_of(j) and not _seek_of(j))
    visits = _load_visits()
    visiting = {v["leader"] for v in visits}

    # Guests overdue at home saddle up first (they don't count as departures).
    keep_visits = []
    visits_dirty = False
    for v in visits:
        if v.get("depart_day", 0) > today_ord or v["leader"] in away \
                or v.get("mission_id") or v.get("reason") == "seek_service" \
                or v.get("visit_id"):
            # A VISIT (visits.py) leaves by its own state machine: 'leaving'
            # on depart_day, the return trip at the farewell or the evening
            # bell (visits.release) - never at this midnight pass.
            # A mission's guest stay is never auto-returned and never asks
            # the lord along: the mission itself sends him home (2.2, F6).
            # A seeker (M1b) has no home to ride back to and the player is
            # never asked along for him: the court takes him on, he moves on
            # or he settles (seekers.daily).
            keep_visits.append(v)
            continue
        if (_siege_at(_conn, v.get("dest"), today_ord) or v.get("reason") == "siege_halt") \
                and _crosses_siege(_conn, v.get("dest"), v.get("home"), today_ord):
            v["depart_day"] = today_ord + 1
            keep_visits.append(v)
            visits_dirty = True
            continue
        # The road shared (travel epic M6): a departing guest may hold a
        # day and ask the player's company home. Asked once, ever.
        if not v.get("invited") and _maybe_invite_player(v, today_ord, events):
            v["invited"] = True
            v["depart_day"] = today_ord + 1
            keep_visits.append(v)
            visits_dirty = True   # a kept-but-changed row must still save
            continue
        inv = pending_invite()
        if inv and inv.get("leader") == v["leader"]:
            _resolve_invite_silence(inv, events)
            clear_invite()
        try:
            from db import arrivals as _arr_dp
            _arr_dp.on_visitor_departure(_conn, v["leader"], v.get("dest"), today_ord)
        except Exception as _ax:
            print(f"[npc-travel] arrivals departure skipped for {v.get('leader')}: {_ax}")
        trip_id = f"trip_{v['leader'][:8]}_{today_ord}_home"
        row = _build_trip(
            v["leader"], v.get("name", "A noble"), int(v.get("tier", 2)),
            v["dest"], v["home"], "npc_return", trip_id,
            {"leader": v["leader"], "companions": v.get("companions") or [],
             "guards": v.get("guards") or []},
            visit=v)
        if row is None:
            _restore_home(v, events)   # no road home? they simply reappear
            continue
        tick_engine.register_journey(row)
        # No line (2026-09-23): a far guest turning for home is nothing the
        # lord sees.
        active_npc += 1
    if visits_dirty or len(keep_visits) != len(visits):
        _save_visits(keep_visits)

    # New departures.
    date = datetime.date.fromordinal(today_ord)
    seasonal = date.month in (3, 6, 9, 12) and date.day <= 7
    departures = 0
    # A ruler held at another's pleasure rides nowhere (the dungeon, 2.4).
    try:
        held_rulers = {r[0] for r in _rows(
            "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN c.id")}
    except Exception:
        held_rulers = set()
    rulers_now = _rulers()
    ruler_ids = _ruler_ids()
    # A ruler with a visit of his own pending (proposed or agreed) saddles for
    # THAT, not for a random errand (visits.daily_step sends him on his day).
    try:
        from db import visits as _v_dp
        pledged = {v["guest"] for v in _v_dp._all_live(_conn)
                   if v.get("state") in ("proposed", "agreed")}
    except Exception as exc:
        print(f"[npc-travel] pledged visits unread: {exc}")
        pledged = set()
    for cid, name, tier in sorted(rulers_now, key=lambda r: _crc(f"order|{r[0]}|{today_ord}")):
        # The caps bound IMMEDIATE departures only. A proposal is a letter, not a
        # journey (visits.MAX_RIDING and its own weekly budget bound those), so
        # a full road never silences the realm's letters.
        capped = departures >= MAX_DEPARTURES_PER_DAY or active_npc >= MAX_ACTIVE_TRIPS
        if cid in away or cid in visiting or cid in held_rulers or cid in pledged:
            continue
        chance = SEASONAL_CHANCE if seasonal else BASE_CHANCE
        if _crc(f"npc_trip|{cid}|{today_ord}") % 10000 >= chance:
            continue
        home = _fort_of(cid)
        if not home or _siege_at(_conn, home, today_ord):
            continue
        dest = _pick_destination(cid, today_ord, home,
                                 forced="visit_liege" if seasonal else None)
        if not dest:
            continue
        dest_cid, dest_name, dest_fort, reason = dest
        if _crosses_siege(_conn, home, dest_fort, today_ord):
            continue
        # D1 (visits epic, 11-05): a RULER riding to another ruler's SEAT
        # writes first - the pick becomes a visit proposal (correspondence.
        # propose_visit: a letter, the host's answer, then visits.daily_step
        # sends the train), never a departure today. Errands to a place, and
        # kin who are not rulers, keep leaving at once: they keep the roads
        # and word_spread's travellers alive (R7).
        to_player = _is_player_keep(dest_cid, dest_fort)
        if dest_cid and (dest_cid in ruler_ids or to_player):
            # ... but a share of those picks rides AT ONCE, unannounced (follow-up
            # A: "a variation of the old system"): a visit record agreed and
            # started today with a short stay - to the player's seat too, rarely
            # (visits.UNANNOUNCED_PLAYER_GAP_DAYS) and unseen until it arrives.
            if not capped and _unannounced_roll(cid, today_ord):
                if _ride_unannounced(cid, dest_cid, reason, today_ord):
                    departures += 1
                    active_npc += 1
                    continue
            if not (dest_cid in ruler_ids and not to_player):
                continue
            if _hand_to_letters(cid, dest_cid, reason, today_ord)                     or _write_to_another(cid, home, dest_cid, today_ord, ruler_ids):
                continue
            # No seat would have him (hosts in the field, a recent visit): he still
            # saddles, for a PLACE - a market, a shrine - as the old random
            # decider sent him (an errand leaves at once and keeps the roads and
            # word_spread's travellers alive). Measured 11-05, see _write_to_another.
            errand = _pick_destination(cid, today_ord, home, forced="errand")
            if not errand or errand[0] is not None or _crosses_siege(_conn, home, errand[2], today_ord):
                continue
            dest_cid, dest_name, dest_fort, reason = errand
        if capped or to_player:
            # (The player is never visited unannounced: the realm writes to him
            # by visits.npc_propose_to_lord, a real letter, a lane of its own.)
            continue
        trip_id = f"trip_{cid[:8]}_{today_ord}_npc"
        guards, comps = _retinue(cid, home, tier, trip_id)
        comps = _invite_companions(cid, comps, trip_id)
        party = {"leader": cid, "companions": comps, "guards": guards}
        stay = STAY_DAYS[0] + _crc(f"stay|{trip_id}") % (STAY_DAYS[1] - STAY_DAYS[0] + 1)
        visit = {"leader": cid, "name": name, "tier": tier, "reason": reason,
                 "home": home, "dest": dest_fort, "host": dest_cid,
                 "stay_days": stay, "guards": guards, "companions": comps,
                 "home_locs": _locs_of([cid] + comps + guards), "beds": {}}
        row = _build_trip(cid, name, tier, home, dest_fort, "npc_visit",
                          trip_id, party, visit)
        if row is None:
            continue
        tick_engine.register_journey(row)
        # No line (2026-09-23): a noble riding out of his own hall is
        # nothing the lord sees from his.
        departures += 1
        active_npc += 1

    # The men who left a lord's service (macro-economy M1b): ride, lodge, get taken on or settle.
    try:
        import sys
        from db import seekers
        seekers.daily(_conn, today_ord, sys.modules[__name__])
    except Exception as exc:
        print(f"[npc-travel] seekers skipped: {exc}")
    try:
        from db import arrivals as _arr_sw
        _arr_sw.daily_sweep(_conn, today_ord)
    except Exception as exc:
        print(f"[npc-travel] arrivals daily_sweep skipped: {exc}")


def _name_of_loc(loc_id):
    row = _one("MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": loc_id})
    return row[0] if row else "a distant keep"


# ---------------------------------------------------------------------------
# Arrival: the guest residency. Return: everyone back in their own beds.
# ---------------------------------------------------------------------------

def _keep_structure(fort_id):
    row = _one(
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' AND s.name CONTAINS 'Keep' "
        "RETURN s.id ORDER BY s.id LIMIT 1", {"fid": fort_id})
    if row:
        return row[0]
    row = _one(
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1", {"fid": fort_id})
    return row[0] if row else None


def _free_guest_room(fort_id):
    for rid, blob in _rows(
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) "
        "WHERE s.type = 'Structure' AND rm.type = 'Room' "
        "RETURN rm.id, rm.blob ORDER BY rm.id", {"fid": fort_id}):
        try:
            role = (json.loads(blob) or {}).get("room_role")
        except (TypeError, ValueError):
            role = None
        if role != "guest_chamber":
            continue
        occ = _one("MATCH (c:Character)-[:SLEEPS_AT]->(rm:LocationNode {id: $r}) "
                   "RETURN c.id ORDER BY c.id LIMIT 1", {"r": rid})
        if not occ:
            return rid
    return None


def _train_tag(v):
    """The key a visiting party's laid pallets are tagged with."""
    return str(v.get("visit_id") or f"lead:{v.get('leader')}")


def _bed_train(conn, v, keep):
    """THE VISITING TRAIN GETS BEDS (user, 11-05): the leader's wife and his
    young children share his room; his guards, knights and other companions
    take a common bed in the host's keep (a guard room, barracks or dorm
    with a free bed, else a pallet at the end of the hall's row). Each one's
    own bed is stashed in v["beds"] first, so _restore_home puts him back in
    it when the party rides home. Mutates `v`; the caller saves it."""
    c = conn or _conn
    if c is None or not keep:
        return
    leader = v.get("leader")
    beds = v.setdefault("beds", {})
    lrow = _one("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(b:LocationNode) "
                "RETURN b.id ORDER BY b.id LIMIT 1", {"id": leader})
    leader_room = lrow[0] if lrow else None
    from db import noble_lodging
    spouses = noble_lodging._safe_spouses_of(c, leader)
    kids = {r[0] for r in _rows(
        "MATCH (:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
        "WHERE coalesce(k.is_dead, false) = false RETURN k.id", {"id": leader})}
    guards = set(v.get("guards") or [])
    tag = _train_tag(v)
    for cid in list(v.get("companions") or []) + list(v.get("guards") or []):
        if not cid or cid == leader:
            continue
        if cid not in beds:
            row = _one("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(b:LocationNode) "
                       "RETURN b.id ORDER BY b.id LIMIT 1", {"id": cid})
            beds[cid] = row[0] if row else None
        young = False
        if cid in kids:
            try:
                from db import visits as _vis_bt
                age = _vis_bt._age(c, cid)
                young = age is not None and age < 14
            except Exception:
                young = False
        if leader_room and (cid in spouses or young):
            _rebed(cid, leader_room)
            continue
        try:
            rrow = _one("MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
            knightly = any("knight" in str(x).lower() for x in ((rrow[0] if rrow else None) or []))
            noble_lodging.bed_visitor_common(c, cid, keep, tag,
                                             garrison_first=(cid in guards or knightly))
        except Exception as exc:
            print(f"[noble_travel] train bed for {cid} skipped: {exc}")


def _rebed(cid, room_id):
    _conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
                  {"id": cid})
    if room_id:
        _conn.execute("MATCH (c:Character {id: $id}), (rm:LocationNode {id: $r}) "
                      "CREATE (c)-[:SLEEPS_AT]->(rm)", {"id": cid, "r": room_id})


def _place(cid, loc_id):
    _conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                  {"id": cid})
    _conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                  "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": loc_id})


def _pop_live_locs(cids):
    try:
        import tick_engine
        locs = tick_engine._get_locations()
        if isinstance(locs, dict):
            for c in cids or ():
                if c:
                    locs.pop(c, None)
    except Exception:
        pass


def on_arrival(conn, j, events, today_ord):
    """An npc_visit journey landed: open the guest residency (or halt outside a besieged enclosure)."""
    c = conn or _conn
    v = dict(j.get("visit") or {})
    dest_s = _siege_at(c, j.get("to"), today_ord)
    if dest_s and _crosses_siege(c, j.get("from") or v.get("home"), j.get("to"), today_ord):
        _halt_outside_siege(c, j, v, dest_s.get("fort") or j.get("to"), int(today_ord or 0), is_return=False)
        return
    if not v:
        return
    from db.journey_runtime import party_cids
    v["arrive_day"] = today_ord
    v["depart_day"] = today_ord + int(v.get("stay_days", 3))
    if v.get("visit_id"):
        # A visit's stay is the NODE's (the lord may have lengthened it while
        # the guest rode): the visit record owns depart_day (visits.py).
        try:
            from db import visits
            dep = visits.on_arrived(conn or _conn, v["visit_id"], today_ord, v)
            if dep is None:
                v.pop("visit_id", None)     # its visit ended: an ordinary guest now
            else:
                v["depart_day"] = dep
        except Exception as exc:
            print(f"[noble_travel] visit arrival skipped: {exc}")

    # Guests live in the keep, not on the bailey grass — castle life only
    # sees people housed under a Structure.
    keep = _keep_structure(j["to"])
    if not keep and v.get("reason") == "seek_service":
        keep = j["to"]      # a keepless fort lodges its seeker in the fort itself: he is HERE, not still at home
    # An UNBIDDEN party (a guest the lord refused, who came anyway) is held at
    # the GATE for the lord's word, not placed in the keep (visits plan R10).
    gate_loc = None
    if v.get("visit_id"):
        try:
            from db import visits as _visits_gt
            if _visits_gt.is_gate(conn or _conn, v["visit_id"]):
                gate_loc = _visits_gt.gate_room(conn or _conn, j["to"])
                if not gate_loc:
                    _visits_gt.clear_gate(conn or _conn, v["visit_id"])   # no map to hold him on
        except Exception as exc:
            print(f"[noble_travel] gate hold skipped: {exc}")
    if gate_loc:
        for cid in party_cids(j):
            _place(cid, gate_loc)
    elif keep:
        for cid in party_cids(j):
            _place(cid, keep)

    # The leader gets a reserved guest chamber if one stands empty; when all
    # guest chambers are full, fall back to knights.assign_bed_for. Either way,
    # their true bed is stashed for the homecoming before SLEEPS_AT is touched.
    old_bed = _one("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(b:LocationNode) "
                   "RETURN b.id ORDER BY b.id LIMIT 1", {"id": v["leader"]})
    prev_sleep_room = old_bed[0] if old_bed else None
    v["prev_sleep_room"] = prev_sleep_room
    v["beds"] = {v["leader"]: prev_sleep_room}

    # The visit row is saved BEFORE the fallback bed: knights.assign_bed_for is
    # noble_lodging.lodge, which knows a guest only by this row (or a 'Guest'
    # role). Without it a visiting RULER reads as a ruler and lodge hands back
    # his home bed, or the host's own solar (castle-beds merge, 11-05).
    visits = [x for x in _load_visits() if x.get("leader") != v["leader"]]
    visits.append(v)
    _save_visits(visits)
    if not gate_loc and not (v.get("reason") == "inspection" and not keep):
        guest_room = _free_guest_room(j["to"])
        if guest_room:
            _rebed(v["leader"], guest_room)
        else:
            try:
                from db import knights
                knights.assign_bed_for(conn or _conn, v["leader"], keep or j["to"])
            except Exception as exc:
                print(f"[noble_travel] fallback guest bed skipped: {exc}")
        if keep:
            _bed_train(conn, v, keep)
            _save_visits(visits)
    if gate_loc:
        # nothing more happens under his roof until the lord opens the gate
        # (visits.let_in -> lodge_gate_visit): the herald cries him at the gate
        from db import drama_engine as _de_gt
        from db import visits as _visits_g2
        _visits_g2.on_gate_arrival(conn or _conn, v["visit_id"], party_cids(j), j["to"],
                                   int(_de_gt.now_abs(conn or _conn) or (int(today_ord) * 1440 + 600)))
        return
    # THE WORD (deed reactions P4): the guest brings the news he has heard.
    try:
        from db import word_spread
        word_spread.carry(conn, v["leader"], j["to"],
                          exclude=party_cids(j))
    except Exception as exc:
        print(f"[noble_travel] guest's word skipped: {exc}")
    if v.get("reason") == "inspection" and not keep:
        return
    try:
        from db import arrivals as _arr, drama_engine as _de
        c = conn or _conn
        _kind = _arr.kind_for_visit(c, v)
        if _kind is not None:
            _now = int(_de.now_abs(c) or (int(today_ord) * 1440 + 600))
            _arr.on_visitor_arrival(c, v["leader"], j["to"], _now, kind=_kind)
        else:
            _arr.place_quiet_arrival(c, v, j["to"])
    except Exception as exc:
        print(f"[noble_travel] arrivals.on_visitor_arrival skipped: {exc}")
    # No line (2026-09-23): a guest received at some other hall is not the
    # lord's to know; one at his own gate he meets with his own eyes.


def _restore_home(v, events):
    """Everyone back where they were before the trip — location and beds."""
    dest = v.get("dest")
    home = v.get("home")
    beds = dict(v.get("beds") or {})
    if v.get("leader") and v["leader"] not in beds and "prev_sleep_room" in v:
        beds[v["leader"]] = v.get("prev_sleep_room")
    if not dest or dest != home:
        _pop_live_locs(
            [v.get("leader")]
            + list(v.get("companions") or [])
            + list(v.get("guards") or [])
            + list((v.get("home_locs") or {}).keys())
            + list(beds.keys())
        )
    for cid, loc in (v.get("home_locs") or {}).items():
        if loc:
            _place(cid, loc)
    if dest and dest != home and _conn is not None:
        try:
            from db import noble_lodging
            # the resident who doubled up for the guest has his room back,
            # and the pallets laid for the guest's men are taken up
            noble_lodging.return_lent_rooms(_conn, v.get("leader"))
            noble_lodging.release_visit_beds(_conn, _train_tag(v))
        except Exception as exc:
            print(f"[noble_travel] lent rooms / train beds release skipped: {exc}")
    for cid, bed in beds.items():
        if dest and dest != home:
            try:
                from db import knights
                knights._strip_from_room_owners(_conn, dest, cid)
            except Exception:
                pass
        _rebed(cid, bed)
    # No line (2026-09-23): a household home again at its own hall is
    # nothing the lord sees.


def on_return_arrival(conn, j, events):
    """An npc_return journey landed: dissolve the residency completely (or halt outside a besieged home)."""
    c = conn or _conn
    v = dict(j.get("visit") or {})
    dest_s = _siege_at(c, j.get("to"))
    if dest_s and _crosses_siege(c, j.get("from") or v.get("dest"), j.get("to")):
        from db import war_leaguer as _wl
        _halt_outside_siege(c, j, v, dest_s.get("fort") or j.get("to"), _wl._today(c), is_return=True)
        return
    if v:
        _restore_home(v, events)
    # THE WORD (deed reactions P4): the guest comes home with what he heard.
    try:
        from db import word_spread
        from db.journey_runtime import party_cids
        leader = (j.get("party") or {}).get("leader") or v.get("leader")             or j.get("char_id")
        word_spread.carry(conn, leader, j.get("to"), exclude=party_cids(j))
    except Exception as exc:
        print(f"[noble_travel] guest's homecoming word skipped: {exc}")


# ---------------------------------------------------------------------------
# Crossings: the player's road meets a noble's road
# ---------------------------------------------------------------------------

def _name_of_loc_conn(conn, loc_id):
    c = conn or _conn
    if c is None or not loc_id:
        return "a distant keep"
    try:
        res = c.execute("MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": loc_id})
        if res.has_next():
            val = res.get_next()[0]
            if val:
                return val
    except Exception:
        pass
    return "a distant keep"


def check_crossing(journeys, events, conn=None):
    """If the player's riding party passes close by an NPC train or a
    knight_patrol circuit, pause the player with a crossing event (once per pair)."""
    import math
    import tick_engine
    from db.journey_runtime import party_frac
    from position_model import road_point_at

    c = conn or _conn or getattr(tick_engine, "_conn", None)
    if journeys is None:
        return

    pj = next((x for x in journeys
               if x.get("v") == 2 and (x.get("is_player") or (not x.get("kind") and x.get("char_id")))), None)
    if (pj is None or pj.get("auto") or pj.get("pending_event")
            or pj.get("state") != "riding" or not pj.get("path")):
        return
    # A SHIP MEETS NO ONE ON THE ROAD (take-ship F15): her path is sea lanes, and a coast road a
    # mile off is no crossing - "hooves on the road ahead" is a land event (and a ship that halts
    # for a rider would stop the voyage for something nobody on deck can see).
    if pj.get("by_sea") or pj.get("mode") == "ship":
        return
    px, py = road_point_at(pj["path"], party_frac(pj))
    resolved = set(pj.get("resolved") or [])
    for nj in journeys:
        if nj is pj or nj.get("v") != 2:
            continue
        nj_kind = str(nj.get("kind", ""))
        if not (nj_kind.startswith("npc_") or nj_kind == "knight_patrol"):
            continue
        if nj_kind == "npc_escape":
            continue   # a fugitive rides under no banners (dungeon, D7)
        if nj.get("by_sea") or nj.get("mode") == "ship":
            continue   # a ship on her lane is no one a road party crosses (F15)
        if nj.get("state") != "riding" or not nj.get("path"):
            continue
        key = f"cross_{nj.get('trip_id')}"
        if key in resolved:
            continue
        nx, ny = road_point_at(nj["path"], party_frac(nj))
        if math.hypot(nx - px, ny - py) > CROSSING_RADIUS:
            continue
        visit = nj.get("visit") or {}
        player_id = pj.get("char_id") or (pj.get("party") or {}).get("leader")
        nj_char_id = nj.get("char_id") or (nj.get("party") or {}).get("leader")
        from db.name_knowledge import knows_name
        known = bool(knows_name(c, player_id, nj_char_id)) if (c is not None and player_id and nj_char_id) else bool(nj.get("char_name"))
        if known:
            name = nj.get("char_name") or ("A household knight" if nj_kind == "knight_patrol" else "A noble")
            name_mid = name
        else:
            from db.rider_fog import WAR_HOST_KIND, _descriptor as _rider_descriptor
            if nj_kind == WAR_HOST_KIND:
                name = _rider_descriptor(nj, None, None)
            elif nj_kind == "knight_patrol":
                gender = None
                roles = ["Household Knight"]
                if c is not None and nj_char_id:
                    try:
                        g = c.execute(
                            "MATCH (c:Character {id: $id}) RETURN c.gender, c.roles",
                            {"id": nj_char_id})
                        if g.has_next():
                            grow = g.get_next()
                            gender = grow[0]
                            roles = list(grow[1] or roles)
                    except Exception:
                        pass
                from db.name_knowledge import stranger_descriptor
                name = stranger_descriptor(roles, gender=gender, is_noble=True)
            else:
                tier = (visit.get("tier") if visit else None) or nj.get("tier")
                _tier_titles = {
                    2: ["County of "],
                    3: ["Duchy of "],
                    4: ["Kingdom of "],
                    5: ["Kingdom of "],
                    "Count": ["County of "],
                    "Duke": ["Duchy of "],
                    "King": ["Kingdom of "],
                    "Emperor": ["Kingdom of "],
                }
                titles = _tier_titles.get(tier)
                # Regalia reads across the road, and so does whether it is a
                # count or a countess riding under it.
                gender = None
                if c is not None and nj_char_id:
                    try:
                        g = c.execute(
                            "MATCH (c:Character {id: $id}) RETURN c.gender",
                            {"id": nj_char_id})
                        gender = g.get_next()[0] if g.has_next() else None
                    except Exception:
                        gender = None
                from db.name_knowledge import stranger_descriptor
                name = stranger_descriptor(None, gender=gender, is_noble=True,
                                           titles=titles)
            name_mid = name[:1].lower() + name[1:] if name else name

        lance_men = int((nj.get("party") or {}).get("lance_men", 0) or 0)
        pj["pending_event"] = {
            "etype": "crossing", "minute": pj.get("minutes_done", 0),
            "key": key, "leg": int(pj.get("leg_index", 0)) + 1,
            "data": {"name": name,
                     "name_mid": name_mid,
                     "known": known,
                     "char_id": nj_char_id or "",
                     "reason": "patrol" if nj_kind == "knight_patrol" else visit.get("reason", ""),
                     "heading": _name_of_loc_conn(c, nj.get("to")),
                     "kind": nj_kind,
                     "county_id": str(nj.get("county_id") or ""),
                     "waypoint_names": list(nj.get("waypoint_names") or []),
                     "bandit_fights": list(nj.get("bandit_fights") or []),
                     "lance_men": lance_men,
                     "party_size": 1 + len((nj.get("party") or {}).get("guards") or [])
                                   + len((nj.get("party") or {}).get("companions") or [])
                                   + lance_men},
        }
        pj["state"] = "event"
        if isinstance(events, list):
            if nj_kind == "npc_war_host":
                events.append("A marching host fills the road ahead — banners, "
                              "carts, and the dust of an army.")
            elif nj_kind == "knight_patrol":
                # no pronoun: a knight may be a Dame (K6)
                events.append(f"Hooves on the road ahead — {name} and the lance, "
                              "riding the county patrol.")
            else:
                events.append(f"Banners on the road ahead — {name}'s "
                              "train, riding the other way.")
        if getattr(tick_engine, "_conn", None) is not None:
            tick_engine.register_journey(pj)
        return


# ---------------------------------------------------------------------------
# Errands: an officer sent abroad on a mission (Realm Statecraft 2.2, Argon F6)
# ---------------------------------------------------------------------------
# The mission (officer_missions) owns the WHEN; this owns the WHERE. The road
# out is a real mounted trip (kind npc_visit) whose visit carries the
# mission's id, so on arrival the ordinary guest residency opens - and that
# stay is never auto-returned (daily_pass skips it), nor counts against
# MAX_ACTIVE_TRIPS. The mission sends him home with end_errand.

ERRAND_STAY_DAYS = 9999      # belt and braces: the mission ends the stay


def _seek_of(j_or_v):
    """True for a seeker's journey row or lodging (reason seek_service, macro-economy M1b)."""
    if not isinstance(j_or_v, dict):
        return False
    return (j_or_v.get("reason") == "seek_service"
            or (j_or_v.get("visit") or {}).get("reason") == "seek_service")


def _mission_of(j_or_v):
    """The mission id a journey row or a visit is tagged with, or ''."""
    if not isinstance(j_or_v, dict):
        return ""
    if j_or_v.get("mission_id"):
        return str(j_or_v["mission_id"])
    return str((j_or_v.get("visit") or {}).get("mission_id") or "")


def errand_of(mission_id, conn=None):
    """{"journey": row|None, "visit": visit|None} for one mission id."""
    out = {"journey": None, "visit": None}
    if conn is not None and _conn is None: configure(conn, _engine)
    if _conn is None or not mission_id: return out
    import tick_engine
    from db import errand_journey as _ej
    js = tick_engine._load_journeys(hydrate=False) if tick_engine._conn is not None else _ej._journeys(_conn)
    out["journey"] = next((j for j in js if _mission_of(j) == mission_id), None)
    out["visit"] = next((v for v in _load_visits() if v.get("mission_id") == mission_id), None)
    return out


def start_errand(cid, name, home_fort, dest_fort, mission_id, host_cid="", *,
                 conn=None, allow_short=False, public=False, reason="errand", county_id=""):
    """Mounted road to dest_fort (days), or timed-hop fallback when `allow_short=True`."""
    if conn is not None and _conn is None: configure(conn, _engine)
    if _conn is None or not home_fort or not dest_fort or _crosses_siege(_conn, home_fort, dest_fort): return None
    if not allow_short and (_engine is None or home_fort == dest_fort): return None
    import tick_engine
    from db import errand_journey as _ej
    trip_id = f"trip_{mission_id}"
    visit = {"leader": cid, "name": name or "An envoy", "tier": 1, "reason": str(reason or "errand"),
             "home": home_fort, "dest": dest_fort, "host": host_cid or "", "stay_days": ERRAND_STAY_DAYS,
             "guards": [], "companions": [], "home_locs": _locs_of([cid]), "beds": {},
             "mission_id": mission_id, "public": bool(public)}
    row = None
    if _engine is not None and home_fort != dest_fort:
        try: row = _build_trip(cid, name or "An envoy", 1, home_fort, dest_fort, "npc_visit", trip_id, {"leader": cid, "companions": [], "guards": []}, visit)
        except Exception as exc: print(f"[npc-travel] errand road for {cid} not built: {exc}")
    if row is None:
        if not allow_short: return None
        row = _ej.timed_hop_row(_conn, cid, name or "An officer", home_fort, dest_fort, trip_id, _ej.MIN_ROAD_MIN, kind="npc_visit", visit=visit, mission_id=mission_id, public=public, county_id=county_id)
    row.update({"mission_id": mission_id, "public": bool(public), **({"county_id": str(county_id)} if county_id else {})})
    if tick_engine._conn is not None: tick_engine.register_journey(row)
    else: _ej._save_journeys_conn(_conn, [x for x in _ej._journeys(_conn) if _mission_of(x) != mission_id] + [row])
    if allow_short: _ej._leave_scene(_conn, cid, _ej._now(_conn))
    return max(1, len(row.get("itinerary") or []))


def open_errand_stay(cid, name, home_fort, dest_fort, mission_id, today_ord,
                     host_cid=""):
    """No road was built: he is simply at their court now (the days were
    kept by the mission). The same residency on_arrival would open."""
    if _conn is None or not dest_fort or _crosses_siege(_conn, home_fort, dest_fort):
        return False
    if errand_of(mission_id)["visit"]:
        return True
    j = {"to": dest_fort, "char_id": cid,
         "party": {"leader": cid, "companions": [], "guards": []},
         "visit": {"leader": cid, "name": name or "An envoy", "tier": 1,
                   "reason": "errand", "home": home_fort, "dest": dest_fort,
                   "host": host_cid or "", "stay_days": ERRAND_STAY_DAYS,
                   "guards": [], "companions": [],
                   "home_locs": _locs_of([cid]), "beds": {},
                   "mission_id": mission_id}}
    on_arrival(_conn, j, [], int(today_ord))
    return True


def _drop_journey(mission_id):
    import tick_engine
    from db import errand_journey as _ej
    load_fn, save_fn = (tick_engine._load_journeys, tick_engine._save_journeys) if tick_engine._conn is not None else ((lambda: _ej._journeys(_conn)), (lambda ks: _ej._save_journeys_conn(_conn, ks)))
    if tick_engine._conn is None and _conn is None: return
    js = load_fn(); keep = [j for j in js if _mission_of(j) != mission_id]
    if len(keep) != len(js): save_fn(keep)


def _drop_visit(mission_id):
    vs = _load_visits()
    keep = [v for v in vs if v.get("mission_id") != mission_id]
    if len(keep) != len(vs):
        _save_visits(keep)


def end_errand(mission_id, today_ord, conn=None):
    """Send him home: from their court a real return trip (npc_return; the
    visit restores his place and bed on arrival); turned on the road out, he
    rides home from whichever end of it is nearer. No road -> he is simply
    home. Returns the days of the road home (0 when he is home at once)."""
    if conn is not None and _conn is None:
        configure(conn, _engine)
    if _conn is None or not mission_id:
        return 0
    import tick_engine
    e = errand_of(mission_id)
    j, v = e["journey"], e["visit"]
    if j is None and v is None:
        return 0
    if j is not None and str(j.get("kind")) == "npc_return":
        return max(1, len(j.get("itinerary") or []) - int(j.get("leg_index") or 0))
    if v is not None:
        src = v.get("dest")
        visit = v
        try:
            from db import arrivals as _arr_ee
            _arr_ee.on_visitor_departure(_conn, v.get("leader"), v.get("dest"), today_ord)
        except Exception as _ax:
            print(f"[npc-travel] arrivals end_errand departure skipped: {_ax}")
        _drop_visit(mission_id)
        if j is not None:
            _drop_journey(mission_id)
    else:
        from db.journey_runtime import party_frac
        visit = dict(j.get("visit") or {})
        src = j.get("to") if party_frac(j) >= 0.5 else j.get("from")
        _drop_journey(mission_id)
    home = visit.get("home")
    leader = visit.get("leader") or (j or {}).get("char_id")
    if not home or not src or src != home:
        _pop_live_locs(
            [leader]
            + list(visit.get("companions") or [])
            + list(visit.get("guards") or [])
        )
    if not home or not src or src == home or _engine is None:
        _restore_home(visit, [])
        return 0
    row = None
    try:
        row = _build_trip(leader, visit.get("name") or "An envoy", 1, src, home,
                          "npc_return", f"trip_{mission_id}_home",
                          {"leader": leader, "companions": [], "guards": []},
                          visit=visit)
    except Exception as exc:
        print(f"[npc-travel] errand road home not built: {exc}")
    if row is None:
        _restore_home(visit, [])
        return 0
    row["mission_id"] = mission_id
    row["public"] = False
    tick_engine.register_journey(row)
    return max(1, len(row.get("itinerary") or []))


def drop_errand(mission_id):
    """He will not ride home (taken, or dead): forget the road and the stay,
    giving back his own bed first (a captive's home must not read as the
    guest chamber he slept in abroad)."""
    if _conn is None or not mission_id:
        return
    e = errand_of(mission_id)
    v = e["visit"] or (e["journey"] or {}).get("visit") or {}
    dest = v.get("dest")
    home = v.get("home")
    beds = dict(v.get("beds") or {})
    if v.get("leader") and v["leader"] not in beds and "prev_sleep_room" in v:
        beds[v["leader"]] = v.get("prev_sleep_room")
    if not dest or dest != home:
        _pop_live_locs(
            [v.get("leader")]
            + list(v.get("companions") or [])
            + list(v.get("guards") or [])
            + list((v.get("home_locs") or {}).keys())
            + list(beds.keys())
        )
    for cid, bed in beds.items():
        if dest and dest != home:
            try:
                from db import knights
                knights._strip_from_room_owners(_conn, dest, cid)
            except Exception:
                pass
        _rebed(cid, bed)
    _drop_journey(mission_id)
    _drop_visit(mission_id)


# ---------------------------------------------------------------------------
# Visits (visits epic, db/visits.py): a stay the record owns
# ---------------------------------------------------------------------------
# NOT start_errand: that hard-codes tier 1, no retinue, public=False, a stay of
# 9999 days and a mission_id - which makes daily_pass keep the guest forever
# and arrivals.kind_for_visit call him an envoy. A visit is a real train
# (retinue by his rank), public like any lord's ride, with the visit's id in
# its OWN key `visit_id` on the visit dict and on the journey row.

_VISIT_REASON = {"homage": "visit_liege", "kin": "visit_kin",
                 "courtship": "visit_kin", "betrothal": "visit_kin",
                 "condolence": "visit_kin"}


def _tier_of(cid):
    """Numeric tier of the best title he holds (TIER_BY_TITLE, as daily_pass
    reads a ruler's); a noble's train is never smaller than a count's. A
    COMMONER (no title, not of a noble house: visits.is_commoner) is tier 0 -
    he rides alone or with his own household, never with guards."""
    best = 2
    try:
        from db import visits as _vis
        if _vis.is_commoner(_conn, cid):
            return 0
    except Exception:
        pass
    try:
        for (tier_s,) in _rows(
                "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                "RETURN t.tier", {"id": cid}):
            best = max(best, TIER_BY_TITLE.get(tier_s, 1))
    except Exception:
        pass
    return best


def _household_party(leader, fort_id):
    """A commoner's company on the road: his spouse and his children under 14,
    those that live in his keep with him, alive, free, and not already spoken
    for by a visit of their own. Never a guard, never a knight."""
    from db import visits as _vis
    skip = set()
    try:
        from db import guests as _g
        skip |= set(_g.lodged_at(_conn, fort_id))
        skip |= set(_vis.live_cids(_conn))
    except Exception as exc:
        print(f"[npc-travel] household skip set unread: {exc}")
    kin = {r[0] for r in _rows(
        "MATCH (p:Character {id: $id})-[:MARRIED_TO]-(k:Character) "
        "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id", {"id": leader})}
    kin |= {r[0] for r in _rows(
        "MATCH (p:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
        "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id", {"id": leader})}
    out = []
    for k in sorted(kin):
        if k in skip or k == leader:
            continue
        age = _vis._age(_conn, k)
        row = _one("MATCH (c:Character {id: $id}) RETURN c.roles", {"id": k})
        if row and "Player" in (row[0] or []):
            continue
        spouse = _one("MATCH (:Character {id: $a})-[:MARRIED_TO]-(:Character {id: $b}) RETURN 1",
                      {"a": leader, "b": k}) is not None
        from db.ages import INFANT_AGE
        if not spouse and (age is None or age < INFANT_AGE or age >= 14):
            continue
        if _vis.home_place(_conn, k) != fort_id:
            continue                    # he does not live where the leader does
        out.append(k)
    return out


def _visit_row_of(visit_id):
    for v in _load_visits():
        if v.get("visit_id") == visit_id:
            return v
    return None


def _drop_visit_journey(visit_id):
    import tick_engine
    js = tick_engine._load_journeys()
    keep = [j for j in js if j.get("visit_id") != visit_id]
    if len(keep) != len(js):
        tick_engine._save_journeys(keep)


def _visit_dict(visit_id, leader, name, tier, home, dest, host_cid, stay_days,
                purpose, guards, comps):
    return {"leader": leader, "name": name or "A noble", "tier": tier,
            "reason": _VISIT_REASON.get(purpose, "visit"), "home": home,
            "dest": dest, "host": host_cid or "", "stay_days": int(stay_days),
            "guards": guards, "companions": comps,
            "home_locs": _locs_of([leader] + comps + guards), "beds": {},
            "visit_id": visit_id, "purpose": purpose}


def start_visit(visit_id, leader, name, home_fort, dest_fort, host_cid,
                stay_days, purpose, today_ord):
    """Put the guest and his train on the mounted road to the host's keep.
    Returns the road in days, or None when no road could be built (no engine,
    no route, a ride under an hour): the caller then places him at once
    (open_visit_stay)."""
    if _conn is None or _engine is None or not home_fort or not dest_fort \
            or home_fort == dest_fort or _crosses_siege(_conn, home_fort, dest_fort, today_ord):
        return None
    import tick_engine
    tier = _tier_of(leader)
    trip_id = f"trip_{visit_id}"
    if tier == 0:
        # a commoner comes alone, or with his wife and little children
        guards, comps = [], _household_party(leader, home_fort)
    else:
        guards, comps = _retinue(leader, home_fort, tier, trip_id)
        comps = _invite_companions(leader, comps, trip_id)
    visit = _visit_dict(visit_id, leader, name, tier, home_fort, dest_fort,
                        host_cid, stay_days, purpose, guards, comps)
    try:
        row = _build_trip(leader, name or "A noble", tier, home_fort,
                          dest_fort, "npc_visit", trip_id,
                          {"leader": leader, "companions": comps,
                           "guards": guards}, visit)
    except Exception as exc:
        print(f"[npc-travel] visit road for {leader} not built: {exc}")
        return None
    if row is None:
        return None
    row["visit_id"] = visit_id
    row["public"] = True            # a lord's visit is public knowledge
    tick_engine.register_journey(row)
    return max(1, len(row.get("itinerary") or []))


def open_visit_stay(visit_id, leader, name, home_fort, dest_fort, host_cid,
                    stay_days, purpose, today_ord):
    """No road was built: he is at their court now (the same residency
    on_arrival opens), alone - there was no road for a train to ride."""
    if _conn is None or not dest_fort or _crosses_siege(_conn, home_fort, dest_fort, today_ord):
        return False
    if _visit_row_of(visit_id):
        return True
    visit = _visit_dict(visit_id, leader, name, _tier_of(leader), home_fort,
                        dest_fort, host_cid, stay_days, purpose, [], [])
    j = {"to": dest_fort, "char_id": leader,
         "party": {"leader": leader, "companions": [], "guards": []},
         "visit": visit}
    on_arrival(_conn, j, [], int(today_ord))
    return True


def lodge_gate_visit(conn, visit_id):
    """The lord opened the gate (visits.let_in): the party that stood at it is
    lodged as any arrival - into the keep, the leader in a guest chamber or a
    bed the keep assigns, the word he brings, and the arrival ceremony
    (arrivals.on_visitor_arrival: the herald, the steward's word, Receive /
    Leave to the steward)."""
    from db.journey_runtime import party_cids
    c = conn or _conn
    v = _visit_row_of(visit_id)
    if not v:
        return False
    fort = v.get("dest")
    keep = _keep_structure(fort)
    cids = [v["leader"]] + list(v.get("companions") or []) + list(v.get("guards") or [])
    if keep:
        for cid in cids:
            _place(cid, keep)
    guest_room = _free_guest_room(fort)
    if guest_room:
        _rebed(v["leader"], guest_room)
    else:
        try:
            from db import knights
            knights.assign_bed_for(c, v["leader"], keep or fort)
        except Exception as exc:
            print(f"[noble_travel] fallback guest bed skipped: {exc}")
    if keep:
        rows = _load_visits()
        row = next((x for x in rows if x.get("visit_id") == visit_id), None)
        if row is not None:
            _bed_train(c, row, keep)
            _save_visits(rows)
    try:
        from db import word_spread
        word_spread.carry(c, v["leader"], fort, exclude=cids)
    except Exception as exc:
        print(f"[noble_travel] guest's word skipped: {exc}")
    try:
        from db import arrivals as _arr, drama_engine as _de
        _now = int(_de.now_abs(c) or 0)
        _arr.on_visitor_arrival(c, v["leader"], fort, _now, kind="noble")
    except Exception as exc:
        print(f"[noble_travel] arrivals.on_visitor_arrival skipped: {exc}")
    return True


def finish_visit_journey(visit_id, today_ord):
    """A riding party whose journey the clock never finished (an offline
    day-stepped run) steps off the road: the same residency, the journey gone."""
    import tick_engine
    for j in tick_engine._load_journeys(hydrate=False):
        if j.get("visit_id") == visit_id and str(j.get("kind")) == "npc_visit":
            from db.journey_runtime import party_cids
            for cid in party_cids(j):
                _place(cid, j["to"])
            on_arrival(_conn, j, [], int(today_ord))
            _drop_visit_journey(visit_id)
            return True
    return False


def _scatter_party(v):
    """The leader cannot ride (dead, held, put out): his people go home without
    him, to their own beds, rather than wait on at a stranger's keep."""
    v2 = dict(v)
    leader = v.get("leader")
    v2["home_locs"] = {c: l for c, l in (v.get("home_locs") or {}).items()
                       if c != leader}
    v2["beds"] = {c: b for c, b in (v.get("beds") or {}).items() if c != leader}
    _restore_home(v2, [])


def release_visit(visit_id, today_ord, scatter=False, why=""):
    """Start the ride home of a lodged guest and his whole party: the return
    trip daily_pass used to build at midnight (npc_return, the visit restores
    his place and bed on arrival). Returns the road in days (0 when they are
    home at once)."""
    if _conn is None or not visit_id:
        return 0
    import tick_engine
    rows = _load_visits()
    v = next((x for x in rows if x.get("visit_id") == visit_id), None)
    if v is None:
        return 0            # scrubbed already (death_engine) or never lodged
    if not scatter and _siege_at(_conn, v.get("dest"), today_ord) \
            and _crosses_siege(_conn, v.get("dest"), v.get("home"), today_ord):
        return 0            # guest held inside besieged enclosure until gates open
    _save_visits([x for x in rows if x is not v])
    leader = v["leader"]
    try:
        from db import arrivals as _arr_rv
        _arr_rv.on_visitor_departure(
            _conn, leader, v.get("dest"), today_ord,
            why="dead" if why in ("guest_dead", "guest_captive") else "")
    except Exception as _ax:
        print(f"[npc-travel] arrivals departure skipped for {leader}: {_ax}")
    inv = pending_invite()
    if inv and inv.get("leader") == leader:
        _resolve_invite_silence(inv, [])
        clear_invite()
    if scatter:
        _scatter_party(v)
        return 0
    trip_id = f"trip_{leader[:8]}_{today_ord}_home"
    row = _build_trip(
        leader, v.get("name", "A noble"), int(v.get("tier", 2)),
        v["dest"], v["home"], "npc_return", trip_id,
        {"leader": leader, "companions": v.get("companions") or [],
         "guards": v.get("guards") or []}, visit=v)
    if row is None:
        _restore_home(v, [])   # no road home? they simply reappear
        return 0
    row["visit_id"] = visit_id
    tick_engine.register_journey(row)
    return max(1, len(row.get("itinerary") or []))


def drop_visit_home(visit_id):
    """Last resort when a return trip cannot be built: the lodging row is
    removed and everyone is simply back in their own beds."""
    rows = _load_visits()
    v = next((x for x in rows if x.get("visit_id") == visit_id), None)
    if v is None:
        return
    _save_visits([x for x in rows if x is not v])
    _restore_home(v, [])


def turn_back_visit(visit_id, today_ord, scatter=False):
    """A visit broke while its party was still on the road out: the whole train
    turns for home from whichever end of the road is nearer (end_errand's
    rule). Without a road, or home at once, they reappear at home."""
    if _conn is None or not visit_id:
        return 0
    import tick_engine
    from db.journey_runtime import party_frac
    j = next((x for x in tick_engine._load_journeys(hydrate=False)
              if x.get("visit_id") == visit_id), None)
    if j is None:
        return release_visit(visit_id, today_ord, scatter=scatter)
    if str(j.get("kind")) == "npc_return":
        return max(1, len(j.get("itinerary") or []) - int(j.get("leg_index") or 0))
    v = dict(j.get("visit") or {})
    leader = v.get("leader") or j.get("char_id")
    home = v.get("home")
    src = j.get("to") if party_frac(j) >= 0.5 else j.get("from")
    _drop_visit_journey(visit_id)
    if scatter:
        _scatter_party(v)
        return 0
    if not home or not src or src == home or _engine is None:
        _restore_home(v, [])
        return 0
    if src != home:
        _pop_live_locs([leader] + list(v.get("companions") or [])
                       + list(v.get("guards") or []))
    row = _build_trip(
        leader, v.get("name") or "A noble", int(v.get("tier", 2)), src, home,
        "npc_return", f"trip_{visit_id}_home",
        {"leader": leader, "companions": v.get("companions") or [],
         "guards": v.get("guards") or []}, visit=v)
    if row is None:
        _restore_home(v, [])
        return 0
    row["visit_id"] = visit_id
    tick_engine.register_journey(row)
    return max(1, len(row.get("itinerary") or []))


def away_cids(conn=None, at_fort=None):
    """Souls not at home (Argon F6; council_session._away_cids asks for this
    name): every rider on a v2 journey, every guest of a residency away from
    home, and every officer whose mission has him abroad (the road-less
    fallback included) or held at a foreign court. `at_fort`: the hall being
    asked about - a guest residing THERE is present, not away."""
    out = set()
    c = conn or _conn
    if c is None:
        return out
    try:
        import tick_engine
        from db.journey_runtime import travelling_cids
        if tick_engine._conn is not None:
            out |= travelling_cids(tick_engine._load_journeys(hydrate=False))
        else:
            res = c.execute("MATCH (g:GameState) RETURN g.journeys")
            if res.has_next():
                raw = res.get_next()[0]
                if raw:
                    out |= travelling_cids(json.loads(raw))
    except Exception as exc:
        print(f"[npc-travel] away: journeys unread: {exc}")
    try:
        if _conn is not None:
            for v in _load_visits():
                if at_fort and v.get("dest") == at_fort:
                    continue
                out.add(v.get("leader"))
                out.update(v.get("companions") or [])
                out.update(v.get("guards") or [])
    except Exception as exc:
        print(f"[npc-travel] away: visits unread: {exc}")
    try:
        from db import officer_missions
        out |= officer_missions.abroad_cids(c)
    except Exception as exc:
        print(f"[npc-travel] away: missions unread: {exc}")
    try:
        # the lord's envoys abroad (posted or being recalled) are away too;
        # one residing at the hall being asked about is present
        from db import diplomacy
        st = diplomacy.load_state(c)
        for e in diplomacy._envoys(st).values():
            if e.get("state") in diplomacy._ENVOY_LIVE and not (
                    at_fort and e.get("dest_fort") == at_fort):
                out.add(e.get("cid"))
    except Exception as exc:
        print(f"[npc-travel] away: envoys unread: {exc}")
    try:
        # the spymaster's placed agents abroad; one working AT the hall being asked about is
        # present (NOT officer_missions.abroad_cids, which has no at_fort)
        from db import spy_staff
        out |= spy_staff.abroad_agent_cids(c, at_fort=at_fort)
    except Exception as exc:
        print(f"[npc-travel] away: spy agents unread: {exc}")
    out.discard(None)
    out.discard("")
    return out
