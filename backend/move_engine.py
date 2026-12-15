"""THE one writer of the player's position (movement-overhaul W3).

Before this module, the player's location lived in three places written by
~14 code paths — an in-memory dict, a persisted LOCATED_IN edge, and the
client's rendered scene — synced by hand and famous for splitting (the W0
probe reproduced a schedule pass silently re-homing a Structure-anchored
player every clock advance). Every mover now routes through here.

Invariants:
  * The PLAYER's live node is a Room or an outdoor node (Settlement /
    Village / Fortification / wilderness POI) — NEVER a Structure. A
    Structure target resolves to its entrance Room ("you cannot stand AT
    a building"); journey arrivals apply the gate law instead (below).
  * Every player move writes BOTH stores: character_locations AND the
    LOCATED_IN edge. Divergence breaks presence, hail, and idle.
  * Arrival law (user decision, 2026-07-16): traveling to a building you
    call HOME lands you in its entrance hall; another lord's castle leaves
    you outside on the grounds (the fort node, pose cleared = the gate);
    an ordinary town building leaves you at the settlement (the client
    walks you to its door).
  * NPC LIVE movement stays a documented fast path — idle_engine and the
    seeding passes write the dict directly (an NPC's LOCATED_IN edge is a
    fort-enrollment ANCHOR, not a live position; per-step edge writes
    would also hammer Kuzu 0.11.3's writer). war_field manages LOCATED_IN
    for camps/fields itself (war_field.py:15). Use set_npc_live/place_npc
    here for one-off NPC placements so the intent stays greppable.

Wiring: main.py calls configure() at boot (the tick_engine pattern);
advance_time is reached through mainref.live_main() — never `import main`
at module scope (the module-duality lesson).
"""

import math

_conn = None
_get_locations = None   # lambda: character_locations
_parley_hook = None     # main-owned carry-or-close; returns bool parley_kept
_party_resolve = None   # main-owned: (old, new, following_lead) -> who crosses with him (bugs-1124 P2)
_get_parley = None      # lambda: active_parley_members (a set)
_pid_cache = None

# The player may stand at any of these without being "inside" somewhere.
OUTDOOR_TYPES = ("Settlement", "Village", "Fortification")

# These rooms are open-air parts of the bailey: a soul standing in one is on
# the castle GROUNDS for anyone looking at the fort from its node. The watch
# is PLACED into them (schedule_model.castle_room_target) and the interior
# tier walks the courtyard as an open-air room — both correct, and the reason
# the grounds cannot be judged by node equality alone.
GROUNDS_ROOM_KEYS = frozenset({
    "courtyard", "gate_passage", "porter_lodge", "battlements",
    "inner_court", "outer_gate",
})
# Open-air rooms of a town or village (e.g. a Market's "Market Ground" plaza):
# they stay real Room nodes in Kuzu for economy/outings/loans, while grounds_of
# maps them up CONTAINS to their enclosing Settlement/Village — the same grounds
# mechanism as GROUNDS_ROOM_KEYS for a Fortification, never a second system.
TOWN_GROUNDS_ROOM_KEYS = frozenset({"plaza"})


def _is_fish_market_struct(name, blob):
    """True when a Structure is a Fish Market (quay shop, NOT the open-air Market Square)."""
    sub = ""
    if blob:
        try:
            import json as _json
            sb = _json.loads(blob) if isinstance(blob, str) else blob
            if isinstance(sb, dict):
                sub = str(sb.get("charter_subcategory") or "")
        except Exception:
            sub = ""
    return "fish" in sub.lower() or "fish" in str(name or "").lower()


def grounds_target_types(blob, *, struct_blob=None, struct_name=None):
    """Ancestral outdoor LocationNode types for an open-air Room blob, or None.

    ONE classification shared by `grounds_of`, `sleep_assign._bedrooms` and
    `generate_on_demand.ensure_enough_beds`: castle bailey rooms (GROUNDS_ROOM_KEYS on
    room_role/plan_key) resolve to Fortification; town open-air plaza rooms
    (TOWN_GROUNDS_ROOM_KEYS on room_role/plan_key/style.kind, covering both newly stamped
    rooms and existing worlds' Market Ground) resolve to Settlement/Village — EXCEPT a
    Fish Market (enterable quay shop, never the open-air market square). Private house
    yards (`style.kind == 'courtyard'` under a house) are NOT matched here and stay indoors."""
    if not isinstance(blob, dict):
        return None
    keys = {blob.get("room_role"), blob.get("plan_key")}
    if keys & GROUNDS_ROOM_KEYS:
        return ("Fortification",)
    st = blob.get("style")
    skind = st.get("kind") if isinstance(st, dict) else None
    if (keys | {skind}) & TOWN_GROUNDS_ROOM_KEYS:
        if (struct_blob is not None or struct_name is not None) and _is_fish_market_struct(
                struct_name, struct_blob):
            return None
        return ("Settlement", "Village")
    return None

# castle grammar: many courts/stairs — a varied plan multiplies stair towers,
# mural passages and wards, so the odds of a blind pick landing in one rise
# with every tier.
NON_DESTINATION_ROLES = frozenset({"stairs", "mural_passage", "garderobe",
                                   "gaol", "cell", "battlements", "loft"})
"""Circulation and lock-up rooms no soul should WANDER into or be offered as
a destination. `parley_turn.py:113-117` records the scar: `pick_adjacent_room`
was a literal random.choice over the rooms sharing a wall, so a steward who
excused himself to see to the accounts had an equal chance of ending up in a
stair or the gaol, and his feet contradicted his own words a second later.
These are places one PASSES THROUGH or is PUT IN, never places one goes."""

# node id -> the outdoor node it counts as standing on (or None). Room blobs
# do not change in play, so one query per node is enough for the session.
_grounds_cache = {}


class MoveBarred(Exception):
    """A door refuses the walk — maps to HTTP 423.

    `kind` is door_locks.door_verdict's WHY (privacy | night_bar | bar |
    lock, None when unknown). Only a PRIVACY refusal may be walked through
    anyway (doors epic WP3, the user's call 2026-09-28): a private room is
    shut by manners, a bar or an iron lock by wood and iron."""

    def __init__(self, narration, can_knock, room_id, kind=None):
        super().__init__(narration)
        self.narration = narration
        self.can_knock = bool(can_knock)
        self.room_id = room_id
        self.kind = kind
        self.can_trespass = kind == "privacy"


class MoveTooFar(Exception):
    """No shared settlement between here and there — maps to HTTP 409."""


class MoveTargetMissing(Exception):
    """No such LocationNode — maps to HTTP 404."""


def configure(conn, get_locations, parley_hook=None, get_parley=None,
              party_resolve=None, same_world=False):
    global _conn, _get_locations, _parley_hook, _get_parley, _pid_cache, _party_resolve
    _conn = conn
    _get_locations = get_locations
    _parley_hook = parley_hook
    _party_resolve = party_resolve
    _get_parley = get_parley
    _pid_cache = None
    _ward[0] = None
    _grounds_cache.clear()
    _drawn_pairs.clear()
    # (w2+3 review neon-F1) a save's reopen of the SAME world keeps the street's memory: wiping
    # it mid-talk dropped every member's stand, and they walked to his elbow after a manual save
    if not same_world:
        _forget_street_memos()


def _rows(q, p=None):
    res = _conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(q, p=None):
    r = _rows(q, p)
    return r[0] if r else None


def player_id():
    global _pid_cache
    if _pid_cache is None:
        row = _one("MATCH (c:Character) WHERE 'Player' IN c.roles "
                   "RETURN c.id LIMIT 1")
        _pid_cache = row[0] if row else None
    return _pid_cache


def _forget_street_memos():
    """The street's per-quarter-hour seeding memo and its layout plans belong
    to ONE world and ONE lord (review 2026-11-10: nothing cleared them, so a
    second world opened in the same process with the same town ids and clock,
    or a new lord whose acquaintance orders the pool differently, found "this
    quarter hour's candidates are asked already" and seeded nobody)."""
    try:
        from db import street_crowd as _sc
        _sc.SEED_MEMO.clear()
        _sc._PLAN_CACHE.clear()
    except Exception:
        pass
    try:        # the lord's earshot and outdoor door crossings of the world that wrote them
        from db import earshot as _ear, npc_scene as _ns, thresholds as _thr
        _ear.clear()
        _ns._STREET_TOWN.clear()
        _thr.clear()
    except Exception:
        pass


def forget_player():
    """Drop the cached player id (succession: the 'Player' role moved)."""
    global _pid_cache
    _pid_cache = None
    _ward[0] = None
    _forget_street_memos()


def player_node():
    """The player's live node from the dict (no literal defaults — the boot
    doctor guarantees placement).

    The dict is seeded lazily (main.fetch_characters -> ensure_character_
    locations), but /api/player/presence is the FIRST call the client makes
    after a world load — it can land before any roster fetch has run. Heal
    in place rather than reporting the player nowhere."""
    locs = _get_locations()
    node = locs.get(player_id())
    if node is None:
        node = ensure_player_placed()
    return node


def node_type(node_id):
    row = _one("MATCH (l:LocationNode {id: $id}) RETURN l.type",
               {"id": node_id})
    return row[0] if row else None


def ancestry(node_id, max_hops=8):
    """CONTAINS chain leaf->root INCLUDING the node itself. Iterative
    single-hop queries — Kuzu 0.11.3 has no reliable `*0..`."""
    chain = []
    seen = set()
    cur = node_id
    while cur and cur not in seen and len(chain) < max_hops:
        seen.add(cur)
        chain.append(cur)
        up = _one("MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode "
                  "{id: $id}) RETURN p.id LIMIT 1", {"id": cur})
        cur = up[0] if up else None
    return chain


def _first_of_types(node_id, types, max_hops=8):
    """First node (self included) of one of `types`, walking CONTAINS up."""
    cur = node_id
    for _hop in range(max_hops):
        if cur is None:
            return None
        row = _one("MATCH (l:LocationNode {id: $id}) RETURN l.type",
                   {"id": cur})
        if row is None:
            return None
        if row[0] in types:
            return cur
        up = _one("MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode "
                  "{id: $id}) RETURN p.id LIMIT 1", {"id": cur})
        cur = up[0] if up else None
    return None


def structure_of(node_id):
    return _first_of_types(node_id, ("Structure",), 4)


def outdoor_of(node_id):
    return _first_of_types(node_id, OUTDOOR_TYPES, 8)


def grounds_of(node_id):
    """The outdoor node a soul at `node_id` counts as standing ON, or None.

    An outdoor node is its own grounds. A bailey room — the yard, the gate
    passage, the porter's lodge, the wall walk — resolves to the Fortification
    that encloses it, because those rooms ARE the castle grounds: the schedule
    posts the watch into them and the interior tier walks them as open air.
    Anything else (a hall, a kitchen, a bedchamber) is indoors: None.

    Memoized per node id — a Room's keys live in its blob and blobs do not
    change in play."""
    if not node_id:
        return None
    if node_id in _grounds_cache:
        return _grounds_cache[node_id]
    out = None
    row = _one("MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob",
               {"id": node_id})
    if row is not None:
        n_type, blob = row[0], row[1]
        if n_type in OUTDOOR_TYPES:
            out = node_id
        elif n_type == "Hamlet":
            # (estates-scene2 review B3) an estate's hamlet (db/estate.HAMLET_TYPE) is out of doors ON its estate: a
            # soul in its fields or lane is seen from the fort's ground, so she is on the fort's grounds
            from db import location_chain as _lc_gr
            out = _lc_gr.hamlet_fort_of_blob(blob)
        elif n_type == "Room":
            try:
                import json as _json
                b = _json.loads(blob) if isinstance(blob, str) else (blob or {})
            except Exception:
                b = {}
            target_types = grounds_target_types(b)
            if target_types:
                chain = ancestry(node_id)[1:]
                if chain:
                    want = set(target_types)
                    check_fish = bool(want & {"Settlement", "Village"})
                    q_types = list(want | ({"Structure"} if check_fish else set()))
                    anc_rows = {r[0]: (r[1], r[2], r[3]) for r in _rows(
                        "MATCH (l:LocationNode) WHERE l.id IN $ids "
                        "AND l.type IN $types RETURN l.id, l.type, l.name, l.blob",
                        {"ids": chain, "types": q_types})}
                    skip_fish = False
                    if check_fish:
                        for anc in chain:
                            ar = anc_rows.get(anc)
                            if ar and ar[0] == "Structure":
                                skip_fish = _is_fish_market_struct(ar[1], ar[2])
                                break
                    if not skip_fish:
                        for anc in chain:
                            ar = anc_rows.get(anc)
                            if ar and ar[0] in want:
                                out = anc
                                break
    _grounds_cache[node_id] = out
    return out


def on_grounds(loc, grounds_id):
    """THE one definition of "standing on these grounds". The grounds painter
    (world_api's life endpoint) and the chat door's reach test both call it,
    so a soul you can SEE from the yard is a soul you can ADDRESS — the two
    oracles disagreeing is exactly the bug this replaced (2026-09-19).

    Degrades to plain equality whenever `grounds_id` is not a grounds node,
    so ordinary interior rooms are untouched."""
    if not loc or not grounds_id:
        return False
    if loc == grounds_id:
        return True
    return grounds_of(loc) == grounds_id


def seed_street(node_id, cap=None):
    """Seed schedule-resolved folk onto an outdoor node so the open air has
    company worth talking to. Returns the number NEWLY seeded.

    Idempotent: souls already standing on these grounds count toward the cap,
    so sighting the same street again does not pile people onto it.

    Must run AFTER the schedule pass — the castle-bubble pass re-homes
    household staff into their plan rooms and silently undid any earlier
    seeding.

    THE CROWD (Living Towns WP-M). `cap` None is the place's drawing budget
    (db/street_crowd.budget: a share of the place's own people, never under a
    village's 12, a town's 36, a city's 48, more on its market day; castle
    grounds 20). A TOWN or VILLAGE draws its pool from ALL its residents in an
    order keyed by (soul, day, hour) — the first sixty by id were the same
    faces from the same corner of the town at every hour — and asks the
    schedule about at most street_crowd.seed_tries(cap) of them a quarter hour,
    street_crowd.SEED_CALL_TRIES in any one call (resolve_schedule through one
    bulk context). Castle grounds keep exactly the old pass below.
    """
    seeded = 0
    try:
        from db.household_generator import role_key_of
        from db.schedule_model import resolve_schedule
        from db import street_crowd as _sc
        _town = _sc.is_town(_conn, node_id)
        _g_date, _minute = _sc.clock(_conn)
        if cap is None:
            _now_m = (_g_date.toordinal() * 1440 + int(_minute or 0) % 1440) if _g_date is not None else None
            cap = _sc.budget(_conn, node_id, g_date=_g_date, now_min=_now_m) if _town else _sc.CASTLE_BUDGET
        locs = _get_locations()
        pid = player_id()
        if _town:
            _bucket = _sc.seed_bucket(_g_date, _minute)
            _pj_sig = _spectacle_sig(node_id, _g_date, _minute)
            _memo = _sc.SEED_MEMO.get(node_id)
            if not _memo or _memo.get("bucket") != _bucket:
                _memo = {"bucket": _bucket, "next": 0, "tries": 0, "pj": _pj_sig}
                _sc.SEED_MEMO[node_id] = _memo
                # A NEW QUARTER HOUR: THE STREET IS SWEPT BEFORE IT IS COUNTED
                # (review 2026-11-10). The tick sweeps only the town the lord
                # stands in; a street seeded while he looked from afar, or
                # left full when he rode off at noon, kept its people in the
                # live map for good, and on his way back in at night they were
                # still "on the street" (and filled the budget, so nobody new
                # was seeded either). Whoever's schedule has left the street
                # goes home here first. (The fair's strangers a reload left unmarked are marked
                # again first, or the sweep would send them home mid-fair.)
                _restore_fair_strangers(node_id, locs, _g_date, _minute, pid)
                try:
                    import tick_engine as _te_sweep
                    _now = (_g_date.toordinal() * 1440 + int(_minute)) if _g_date else int(_minute)
                    _te_sweep._street_home_sweep(node_id, locs, set(), _now, force=True,
                                                 record_crossings=False)
                except Exception as _exc:
                    print(f"[street] stale street not swept for {node_id}: {_exc}")
            elif _memo.get("pj", ()) != _pj_sig:
                _memo["next"] = 0
                _memo["tries"] = 0
                _memo["pj"] = _pj_sig
        from db.earshot import _hamlet_id as _ham_id
        _ham_ex = None if _town else _ham_id(node_id)
        already = {cid for cid, loc in list(locs.items())
                   if cid != pid and loc != _ham_ex and on_grounds(loc, node_id)}
        if _town:
            # (MKT B3/B5) Wake daytime Market staff sitting on their bare Structure anchor
            # (after boot or overnight sleep off-street) onto Market Ground via set_npc_live.
            try:
                import world_clock as _wc_ss
                _is_nt = (_wc_ss.household_night(_g_date, _minute) if _g_date
                          else _wc_ss.is_night(_minute))
                if not _is_nt:
                    from db import merchant_travel as _mt_ss
                    _ms_ss = _mt_ss.market_structure_of(_conn, node_id)
                    if _ms_ss:
                        seeded += seed_plaza_staff(_ms_ss, only_anchored=True)
            except Exception:
                pass
            # THE FAIR'S STRANGERS (db/town_fair.py) are drawn to the square before the town's
            # own people take the budget; `already` grows by them and `seeded` counts them.
            seeded += _seed_fair_strangers(node_id, cap, already, _g_date, _minute, pid)
        try:
            import mainref
            _main = mainref.live_main()
            in_parley = set(getattr(_main, "active_parley_members", None) or [])
        except Exception:
            in_parley = set()
        if _g_date and len(already) < cap:
            try:
                from db import keep_errands as _ke_ss
                _ke_n = _ke_ss.seed_visitors(
                    _conn, node_id, _g_date, (_minute or 0) / 60.0,
                    locations=locs, parley_members=in_parley)
                if _ke_n:
                    seeded += _ke_n
                    already = {cid for cid, loc in list(locs.items())
                               if cid != pid and loc != _ham_ex and on_grounds(loc, node_id)}
            except Exception:
                pass
        if len(already) >= cap:
            return seeded
        if _town:
            if _memo["tries"] >= _sc.seed_tries(cap):
                return seeded  # this quarter hour's candidates are asked already

        try:
            from db.journey_runtime import travelling_cids
            try:
                _lj = _load_journeys
            except NameError:
                import tick_engine
                _lj = getattr(tick_engine, "_load_journeys", lambda: [])
            away = travelling_cids(_lj())
        except Exception:
            away = set()
        try:
            from db import render_day
            away = set(away) | render_day.away_cids(_conn)
        except Exception:
            pass
        if _g_date:
            _hf_ss = ((_minute or 0) % 1440) / 60.0
            try:
                from db import keep_errands as _ke_aw
                away = set(away) | _ke_aw.away_cids(_conn, node_id, _g_date, _hf_ss)
            except Exception:
                pass
            try:
                from db import town_rites as _tr_aw
                away = set(away) | _tr_aw.away_cids(_conn, node_id, _g_date, _hf_ss)
            except Exception:
                pass

        try:
            from db import idle_engine
            searching = idle_engine.active_searchers() \
                | idle_engine.active_followers() \
                | idle_engine.active_leaders() \
                | idle_engine.active_posers() \
                | idle_engine.walking_cids()
        except Exception:
            searching = set()
        # An errand-engaged soul's feet belong to the errand — INCLUDING the
        # summon-stage wait, where no search/follow note exists. Without this
        # the valet shadow/rota reclaimed a waiting page, so the summoned
        # soul's follow armed cold and died ("she said 'I will go at once'
        # and never came", live play).
        try:
            from db import errand_engine
            searching |= errand_engine.active_actor_cids()
        except Exception:
            pass
        # The rest of the bug class (audit 2026-07-20): background-scene
        # talkers, summons-deciders, door-held and approach-staged seekers —
        # all held without a search/follow note, all invisible to this pass
        # until now. idle_engine.spoken_for_cids() is their one voice.
        try:
            searching |= idle_engine.spoken_for_cids()
        except Exception:
            pass

        if _town:
            return seeded + _seed_town_street(node_id, cap, already, _memo, _g_date, _minute,
                                              in_parley | away | searching, pid)

        # Placeholders included: the law is that EVERY soul has one real
        # location, and a wisp costs nothing to stand on a street — the LLM
        # only wakes when you hail one. Excluding them here emptied the town
        # the moment the painter stopped reading schedules.
        # Anchored ON the node, or in anything one CONTAINS hop below it: two
        # plain queries joined in Python (Kuzu law 1 - a correlated EXISTS{}
        # answers differently per world) and a stable id order before the
        # 60-soul window (query law - the old bare LIMIT kept whichever 60
        # Kuzu returned first).
        _by_id = {}
        for q in (
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $sid}) "
            "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles",
            "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(l:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles",
        ):
            for row_c in _rows(q, {"sid": node_id}):
                _by_id.setdefault(row_c[0], row_c)
        pool = []
        for _cid in sorted(_by_id)[:60]:
            row_c = _by_id[_cid]
            # The spymaster's web stays covert: an unfiltered pick lined
            # the grounds with five identical "A shadow" figures.
            if {"Shadow", "Contact"} & set(row_c[1] or []):
                continue
            pool.append(row_c)

        infants = set()
        try:
            from db.ages import is_infant
            from db.memory_gen import _age_on
            t_ids = [cid for cid, _r in pool]
            if t_ids:
                row_g = _one("MATCH (g:GameState) RETURN g.current_date")
                cur_date = row_g[0] if row_g else None
                if isinstance(cur_date, str):
                    try:
                        from datetime import date as _date_cls
                        cur_date = _date_cls.fromisoformat(cur_date.split("T")[0])
                    except Exception:
                        pass
                if cur_date:
                    for r_cid, dob in _rows(
                            "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob",
                            {"ids": t_ids}):
                        if is_infant(_age_on(dob, cur_date)):
                            infants.add(r_cid)
        except Exception:
            infants = set()

        # Real castle staff (the watch, the porter) ahead of misc folk.
        pool.sort(key=lambda r: (0 if role_key_of(r[1] or []) else 1,
                                 r[0]))
        for cid, _roles in pool:
            if len(already) + seeded >= cap:
                break
            if cid in already:
                continue
            if cid in in_parley or cid in away or cid in searching or cid in infants:
                continue  # spoken for by another engine right now — not this pass's soul to move
            sched = resolve_schedule(_conn, cid, roles=_roles)
            # ONLY AN OUTDOOR POST, AND NEVER OUT OF A ROOM (bug inbox 20261202-220031, user:
            # "two positions in the world at the same time"): every castle branch of the schedule
            # answers the fort for its household ("At their labours" in a kitchen, a child "About
            # the streets"), and only `outdoor` means the open grounds (schedule_model's own note:
            # "painted the whole household into the bailey; this flag is how it can"). A soul the
            # live map has under a roof stays there - she walks out on her own feet (the castle
            # pass, the rota), never lifted onto the grounds by a look at them (GET /life seeds).
            _here_sd = locs.get(cid)
            if sched and sched.get("node") \
                    and sched["node"]["id"] == node_id and sched.get("outdoor") \
                    and not (_here_sd and node_type(_here_sd) == "Room"
                             and grounds_of(_here_sd) is None):
                locs[cid] = node_id
                seeded += 1
    except Exception as exc:
        print(f"[move] outdoor seeding skipped: {exc}")
    return seeded


# What a soul does AT HOME (schedule_model's own words). For one whose home is
# the bare town node these still answer "the town": not the street.
_INDOOR_AT_HOME = ("Asleep", "At the hearth", "At table", "Breaking their fast",
                   "At prayer", "Keeping the day at the hearth",
                   "At their labours")


def _restore_fair_strangers(node_id, locs, g_date, minute, pid):
    """A SAVE RELOADED MID-FAIR (review 2026-11-12): the strangers stand on the street (the saved
    character_locations) but town_fair.VISITING is a per-process memo and comes back empty. The
    day's roll is a pure keyed order, so a stranger of it already standing here is marked as
    visiting again - BEFORE the street is swept, else the sweep reads her as a stray and sends her
    home mid-fair and a second batch is stood where the first was."""
    try:
        from db import town_fair as _tf
        if not g_date or not _tf.strangers_open(_conn, node_id, g_date, minute):
            return 0
        n = 0
        for cid in _tf.visitors(_conn, node_id, g_date):
            if (cid != pid and on_grounds(locs.get(cid), node_id)
                    and (_tf.VISITING.get(cid) or {}).get("sid") != node_id
                    and _tf.note_visiting(_conn, cid, node_id, g_date)):
                n += 1
        return n
    except Exception as exc:
        print(f"[street] the fair's strangers not restored for {node_id}: {exc}")
        return 0


def _seed_fair_strangers(node_id, cap, already, g_date, minute, pid):
    """THE FAIR'S STRANGERS (Living Towns, db/town_fair.py): while a chartered town's fair is open
    (09:00-18:00 of its three days) up to STRANGER_SHARE of the street budget is thin souls of the
    county's OTHER places, in the day's keyed order, drawn to the square. Each is stood on the
    town's street (`locs`) and marked as visiting the fair (town_fair.VISITING: resolve_schedule
    answers "Visiting the fair" for her until closing, so the street sweep leaves her be; after
    closing it sends her home, her own place's house). Idempotent: the strangers already standing
    count toward the share. `already` (the street's souls) grows by whoever is stood. Returns how
    many were stood now."""
    try:
        from db import town_fair as _tf
        if not g_date or not _tf.strangers_open(_conn, node_id, g_date, minute):
            return 0
        room = _tf.stranger_room(_conn, node_id, g_date, cap)
        here = sum(1 for cid in already if (_tf.VISITING.get(cid) or {}).get("sid") == node_id)
        if here >= room:
            return 0
        roll = _tf.visitors(_conn, node_id, g_date)
        if not roll:
            return 0
        try:
            import mainref
            held = set(getattr(mainref.live_main(), "active_parley_members", None) or [])
        except Exception:
            held = set()
        locs = _get_locations()
        n = 0
        for cid in roll:
            if here + n >= room or len(already) >= cap:
                break
            if cid in already or cid == pid or cid in held:
                continue
            if not _tf.note_visiting(_conn, cid, node_id, g_date):
                break
            locs[cid] = node_id
            already.add(cid)
            n += 1
        return n
    except Exception as exc:
        print(f"[street] the fair's strangers skipped for {node_id}: {exc}")
        return 0


def _spectacle_views(node_id, g_date, minute):
    """(now_min, views) for active public_justice spectacles on `node_id`, or (None, [])."""
    if g_date is None:
        return None, []
    try:
        from db import public_justice as _pj
        now_min = g_date.toordinal() * 1440 + int(minute or 0) % 1440
        return now_min, _pj.street_view(_conn, node_id, now_min)
    except Exception:
        return None, []


def _spectacle_sig(node_id, g_date, minute):
    """Compact signature of active public_justice spectacles on `node_id` at `(g_date, minute)`.
    Empty tuple when none are active so SEED_MEMO is untouched on ordinary days."""
    now_min, views = _spectacle_views(node_id, g_date, minute)
    if not views:
        return ()
    sig = []
    for s in views:
        lo, hi = int(s.get("crowd_lo") or 0), int(s.get("crowd_hi") or 0)
        hlo, hhi = int(s.get("hold_lo") or 0), int(s.get("hold_hi") or 0)
        in_crowd = (lo - 8 <= now_min < hi + 8)
        if hhi > hlo:
            in_hold = (hlo <= now_min < hhi) or (
                s.get("doom") == "hang" and s.get("state") == "scheduled" and now_min == hhi)
        else:
            in_hold = (s.get("doom") == "hang" and s.get("state") == "scheduled"
                       and int(s.get("start") or 0) - 20 <= now_min <= int(s.get("start") or 0))
        sig.append((s.get("id") or "", s.get("state") or "", in_crowd, in_hold))
    return tuple(sig)


def _spectacle_subjects(views, now_min):
    """Living non-player subject cids actively held or staged for a spectacle at `now_min`,
    in deterministic spectacle order."""
    if not views or now_min is None:
        return []
    want = []
    for s in views:
        cid = s.get("subject") or ""
        if not cid:
            continue
        doom = s.get("doom") or ""
        state = s.get("state") or ""
        hlo, hhi = int(s.get("hold_lo") or 0), int(s.get("hold_hi") or 0)
        if doom in ("stocks", "flog"):
            if state == "occurred" and hlo <= now_min < hhi:
                want.append(cid)
        elif doom == "hang" and state == "scheduled":
            walk_lo = hlo if hhi > hlo else int(s.get("start") or 0) - 20
            walk_hi = hhi if hhi > hlo else int(s.get("start") or 0)
            if walk_lo <= now_min <= walk_hi:
                want.append(cid)
    if not want:
        return []
    want = list(dict.fromkeys(want))
    alive = {r[0] for r in _rows(
        "MATCH (c:Character) WHERE c.id IN $ids "
        "AND NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id", {"ids": want})}
    return [c for c in want if c in alive]


def _spectacle_watchers(node_id, pool, views, g_date, minute, now_min):
    """Resident cids in `pool` whose public_justice crowd die sends them to watch an active
    spectacle on `node_id` right now (pure in-memory check; resolve_schedule still vets them)."""
    if not views or g_date is None or now_min is None:
        return set()
    if not any(int(s.get("crowd_lo") or 0) - 8 <= now_min < int(s.get("crowd_hi") or 0) + 8
               for s in views):
        return set()
    try:
        from db import public_justice as _pj
    except Exception:
        return set()
    out = set()
    for cid, (roles, _ph, _ltype, is_noble) in pool.items():
        if is_noble or ({"Shadow", "Contact", "Visiting"} & set(roles)):
            continue
        try:
            if _pj.schedule_watch(_conn, cid, node_id, g_date, minute):
                out.add(cid)
        except Exception:
            continue
    return out


def _seed_town_street(node_id, cap, already, memo, g_date, minute, held, pid):
    """seed_street's pass for a TOWN or VILLAGE (Living Towns WP-M). Returns
    the number newly seeded.

    The pool is EVERY living resident anchored on the node or one CONTAINS hop
    below it (two plain queries joined in Python, Kuzu law 1), ordered by
    street_crowd.order_key (soul, day, hour): stable within the hour, other
    faces through the day. When a public_justice spectacle is active on this
    green (OI-1073), held/condemned subjects and WATCHING residents are seeded
    FIRST ahead of normal street order so 06:00 dawn hangings and noon
    stocks/floggings fill the square even while ordinary townsfolk sleep.
    Souls the lord has met come first, then written
    souls, then the rest. A WRITTEN resident of one of the town's houses is
    seeded like anyone else whose schedule says the street (review 2026-11-10:
    they were left out because tick_engine's town loop pulled every written
    resident home on its next tick; it now leaves one whose day is in the
    street where she is, so the two agree). A soul anchored on the town node
    ITSELF (no house yet) has that node as her "home" in every answer of the
    schedule, asleep or at table too: she is seeded only for an activity that
    is out of doors.

    At most street_crowd.seed_tries(cap) souls are asked a quarter hour, and
    at most street_crowd.SEED_CALL_TRIES in one call (a city's street fills
    over the first calls of the quarter, not in one long request); `memo`
    carries where the last call stopped, so a later call in the same quarter
    goes on down the order instead of re-asking. Every answer asked here is
    kept for the open /life request (street_crowd.life_memo_note), which then
    does not ask it again."""
    from db import street_crowd as _sc
    from db.schedule_model import resolve_schedule

    locs = _get_locations()
    pool = {}
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $sid}) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.is_placeholder, false), l.type, coalesce(c.is_noble, false)",
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(l:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.is_placeholder, false), l.type, coalesce(c.is_noble, false)",
    ):
        for cid, roles, ph, ltype, noble in _rows(q, {"sid": node_id}):
            pool.setdefault(cid, (list(roles or []), bool(ph), ltype, bool(noble)))

    # PUBLIC JUSTICE SPECTACLE PRIORITY (OI-1073): seed actively held/condemned subjects
    # onto the green FIRST (even if anchored elsewhere, e.g. a flogged villager or a
    # condemned soul awaiting dawn), guarding against duplicates, held engines and cap.
    _pj_now, _pj_views = _spectacle_views(node_id, g_date, minute)
    _pj_subjects = _spectacle_subjects(_pj_views, _pj_now) if _pj_views else []
    seeded = 0
    picked = set()
    for cid in _pj_subjects:
        if len(already) + seeded >= cap:
            return seeded
        if cid == pid or cid in already or cid in picked or cid in held:
            continue
        locs[cid] = node_id
        picked.add(cid)
        seeded += 1
    if len(already) + seeded >= cap:
        return seeded

    met = set()
    if pid:
        met = {r[0] for r in _rows(
            "MATCH (p:Character {id: $pid})-[:HAS_MET]-(m:Character) RETURN DISTINCT m.id",
            {"pid": pid})}
    day_key = str(g_date) if g_date else "day"
    hour = minute // 60

    try:
        from db import town_fair as _tf
        _cast = _tf.cast_ids(_conn, node_id, g_date) if g_date else set()
    except Exception:
        _cast = set()
    try:
        # a village's manor court holds the green: its reeve and parties are drawn first
        from db import village_life as _vl
        if g_date:
            _cast = set(_cast) | _vl.cast_ids(_conn, node_id, g_date, minute)
    except Exception:
        pass

    from db.schedule_model import MARKET_WARDEN_ROLES, TOWN_WATCH_ROLES, town_watch_cids
    _watch_cids = town_watch_cids(_conn, node_id, g_date=g_date)
    _pj_watchers = _spectacle_watchers(node_id, pool, _pj_views, g_date, minute, _pj_now)

    def tier(cid):
        roles, ph, ltype, _noble = pool[cid]
        if cid in _pj_watchers:
            if cid in met:
                return -4
            return -3 if not ph else -2
        rset = set(roles)
        if ("Visiting" in rset or "Merchant" in rset or cid in _cast
                or (rset & MARKET_WARDEN_ROLES) or (rset & TOWN_WATCH_ROLES)
                or cid in _watch_cids):
            return -1        # visiting/at-home merchants, market wardens, watchmen, performers/criers first
        if cid in met:
            return 0
        return 1 if not ph else 2

    order = sorted(
        (cid for cid, (roles, ph, ltype, _noble) in pool.items()
         # the spymaster's web stays covert (as the castle pass)
         if not ({"Shadow", "Contact"} & set(roles))),
        key=lambda c: (tier(c), _sc.order_key(c, day_key, hour, minute=minute), c))
    window = []
    i = memo["next"]
    tries_q = _sc.seed_tries(cap)
    room = min(tries_q - memo["tries"], _sc.SEED_CALL_TRIES)
    while i < len(order) and len(window) < room:
        cid = order[i]
        if cid not in already and cid not in picked and cid not in held:
            window.append((i, cid))
        i += 1
    if not window:
        memo["next"] = i
        memo["tries"] = tries_q if i >= len(order) else memo["tries"]
        return seeded
    ctx = _sc.street_ctx(_conn, node_id, [c for _i, c in window])
    infants = set()
    try:
        from db.ages import is_infant
        from db.memory_gen import _age_on
        if g_date:
            for _i, cid in window:
                f = ctx.flags.get(cid)
                if f and f[2] and is_infant(_age_on(f[2], g_date)):
                    infants.add(cid)
    except Exception:
        infants = set()
    for idx, cid in window:
        if len(already) + seeded >= cap:
            break
        memo["next"] = idx + 1
        memo["tries"] += 1
        if cid in already or cid in picked or cid in held or cid in infants:
            continue
        sched = resolve_schedule(_conn, cid, roles=pool[cid][0], ctx=ctx)
        _sc.life_memo_note(node_id, cid, sched)
        if sched and sched.get("node") and sched["node"]["id"] == node_id:
            if (pool[cid][2] in ("Settlement", "Village", "Hamlet")
                    and str(sched.get("activity") or "") in _INDOOR_AT_HOME):
                continue   # "home" is the bare town node: she is not in the street
            locs[cid] = node_id
            picked.add(cid)
            seeded += 1
    else:
        memo["next"] = max(memo["next"], i)
    return seeded


def entrance_room_of(structure_id):
    """The structure's entrance Room: the room its PARENT connects into
    (world_api's entrances shape, made deterministic), else the GROUND-floor
    room, first-by-id, under its roof.

    The fallback ordered by z_level ascending until 2026-08-10, which is the
    wrong law for anything with a cellar: a tower keep's undercroft sits at
    z -1 and won a plain ascending sort every time, so a missing parent->room
    edge dropped arrivals into the stores. Ground floor first (abs z 0), then
    outward from it, preferring up over down — nobody enters through a cellar.
    The client already carries this rule (InteriorTier opens `currentLevel` on
    z0, "not the lowest"); this is the server half of it.
    """
    row = _one(
        "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}), "
        "(p)-[e:CONNECTS_TO]->(r:LocationNode)<-[:CONTAINS]-(s) "
        "WHERE NOT p.type IN $interior AND r.type = 'Room' "
        "RETURN DISTINCT r.id ORDER BY r.id LIMIT 1",
        {"id": structure_id,
         "interior": ["Structure", "Room", "Window", "AssetPoint"]})
    if row:
        return row[0]
    row = _one(
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' "
        "RETURN r.id ORDER BY abs(r.z_level), r.z_level DESC, r.id LIMIT 1",
        {"id": structure_id})
    return row[0] if row else None


_HIDDEN_CANDIDATE_TYPES = frozenset({
    "Mine", "Structure", "Room", "Window", "AssetPoint",
})


def _hidden_ids():
    if _conn is None:
        return frozenset()
    from db import sites
    return sites.hidden_ids(_conn)


def _is_hidden_target(node_id, n_type=None, hidden=None):
    if not node_id or _conn is None:
        return False
    if hidden is None:
        if n_type is not None and n_type not in _HIDDEN_CANDIDATE_TYPES:
            return False
        hidden = _hidden_ids()
    if not hidden:
        return False
    if node_id in hidden:
        return True
    if n_type in ("Room", "Structure", "Window", "AssetPoint"):
        for anc in ancestry(node_id, max_hops=4)[1:]:
            if anc in hidden:
                return True
    return False


def _town_grounds_of(room_id):
    """Parent Settlement/Village when `room_id` is an open-air town Room (e.g.
    Market Ground), else None. Reads `grounds_of` — one classification."""
    if not room_id or node_type(room_id) != "Room":
        return None
    g = grounds_of(room_id)
    if g and node_type(g) in ("Settlement", "Village"):
        return g
    return None


def _resolve_crossing_room(crossing_id, hidden=None):
    """Resolve a Crossing node to the entrance Room of its Toll House or open-air scene."""
    import world_api as _wapi_c
    from db.generate_on_demand import ensure_structure_interior
    hid = hidden if hidden is not None else (_wapi_c._hidden_ids() if _wapi_c._conn is not None else frozenset())
    with _wapi_c._generation_lock:
        place = _wapi_c._crossing_place(crossing_id, hid, conn=_conn)
        room = entrance_room_of(place)
        if room is None:
            ensure_structure_interior(_conn, place)
            room = entrance_room_of(place)
    return room


def resolve_target(target_id, hidden=None):
    """(node_id, node_type, resolved_from). Structures resolve to their
    entrance Room — the standing-position invariant — EXCEPT when that room is
    an open-air town plaza (e.g. Market Ground), which resolves up to its parent
    Settlement/Village so the player's view never opens a separate interior for
    the market. So does a wilderness POINT (a node whose type is a biome): it is
    entered as its place — the landmark that hosts it, else its own scene
    Structure — made on first need (db/open_country.place_of_point). A built
    landmark is made a host on first need too, so its entrance is the open
    ground before its door."""
    t = node_type(target_id)
    if t is None or _is_hidden_target(target_id, t, hidden=hidden):
        raise MoveTargetMissing(f"no such place: {target_id}")
    from db import open_country
    if t in open_country.BIOMES:
        room = entrance_room_of(open_country.place_of_point(_conn, target_id))
        if room is None:
            raise MoveTargetMissing(
                f"{target_id} has no scene to stand in yet")
        return room, "Room", target_id
    if t == "Crossing":
        room = _resolve_crossing_room(target_id, hidden=hidden)
        if room is None:
            raise MoveTargetMissing(
                f"{target_id} has no scene to stand in yet")
        return room, "Room", target_id
    if t == "Structure":
        if open_country.needs_host(_conn, target_id):
            open_country.ensure_landmark_host(_conn, target_id)
        room = entrance_room_of(target_id)
        if room is None:
            # Hollow Structure (rooms not yet materialized): build on first entry
            # under world_api._generation_lock (lock order: _TRAVEL_LOCK -> _generation_lock)
            # so POST /api/room/travel carries an open parley across the threshold.
            from db.generate_on_demand import ensure_structure_interior
            import world_api as _wapi_rt
            with _wapi_rt._generation_lock:
                ensure_structure_interior(_conn, target_id)
                room = entrance_room_of(target_id)
        if room is None:
            raise MoveTargetMissing(
                f"{target_id} has no rooms to stand in yet")
        tg = _town_grounds_of(room)
        if tg:
            return tg, node_type(tg), target_id
        return room, "Room", target_id
    if t == "Room":
        tg = _town_grounds_of(target_id)
        if tg:
            return tg, node_type(tg), target_id
    return target_id, t, None


def at_scheduled_post(cid, sched):
    """Is this soul truly standing where the schedule says — at the duty's
    node, or inside it? The prompt builder and the roster both ask this
    before describing anyone as mid-task: a soul co-present with the player
    AWAY from their post used to be narrated 'at her ledgers' while
    strolling the bailey beside him (the sister-ledgers lie)."""
    if not sched or not sched.get("node"):
        return False
    live = _get_locations().get(cid)
    if not live:
        return False
    nid = sched["node"]["id"]
    return nid == live or nid in ancestry(live)


def player_inside(node_id):
    """Authoritative presence: is the player at/inside node_id?"""
    node = player_node()
    chain = ancestry(node) if node else []
    ntype = node_type(node) if node else None
    return {
        "node": node_id,
        "present": bool(node) and (node_id == node or node_id in chain),
        "player_node": node,
        "player_node_type": ntype,
        "chain": chain,
    }


_ward = [None]     # the ward latch as last read/written (None = unread); persisted in war_state["ward"]


def _ward_track(old_node, new_node):
    """PLAN_SALLY D3: the player crossing from a castle's keep onto the town node it is embedded in latches that fort
    (the bailey is the besieged enclosure; the town's streets are not); any other move clears it. Never raises."""
    try:
        from db import war_engine as _we
        if old_node and old_node == new_node:
            return      # a same-node re-placement is no move: the latch stands
        if _ward[0] is None:
            _ward[0] = str(_we._load_state(_conn).get("ward") or "")
        want = ""
        if old_node and old_node != new_node and node_type(new_node) in ("Settlement", "Village"):
            link = castle_link(new_node)
            if link is not None and link["fort_id"] in ancestry(old_node):
                want = link["fort_id"]
        if want != _ward[0]:
            st = _we._load_state(_conn)
            st["ward"] = want
            _we._save_state(_conn, st)
            _ward[0] = want
    except Exception as exc:
        print(f"[move] ward latch skipped: {exc}")


def _room_changed(cid, old, new, *, arrival=False, stay=False):
    """Bookings follow rooms: a soul who changes room leaves her chair, a bare
    soul dresses on departure, and an intentional entry sees the room."""
    if old != new and _conn is not None:
        from db import idle_engine as _ie_rc
        _ie_rc._room_change_effects(
            _conn, _get_locations(), cid, old, new, arrival, stay, player_id())


_UNSET = object()


def _write_both(cid, node_id, old=_UNSET):
    locs = _get_locations()
    _old = locs.get(cid) if old is _UNSET else old
    if _old is None and cid == player_id():     # a cold dict: the true old node is the edge about to be deleted
        _r = _one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id LIMIT 1", {"id": cid})
        _old = _r[0] if _r else None
    locs[cid] = node_id
    try:
        from db import infant_care as _ic_wb
        _ic_wb.sync_carried_location(_conn, cid, node_id, locations=locs)
    except Exception:
        pass
    _room_changed(cid, _old, node_id)
    _conn.execute(
        "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) "
        "DELETE r", {"id": cid})
    _conn.execute(
        "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
        "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": node_id})
    if cid == player_id():
        _ward_track(_old, node_id)


def _party_cross(pid, old_node, new_node, following_lead=None, from_room=None,
                 first_to=None, path=None):
    """THE PARTY MOVE (bugs-1124 P2): judge who crosses with the lord BEFORE
    anything is written, then write him and every carried partner into the
    live map in ONE step (idle_engine.party_place, under its leaf lock), then
    the Kuzu edge and the bookings. The walk used to be a split write - the
    lord first, his company in the move hook after the schedule pass - and
    the pass (or a racing /api/idle/pulse) saw the pair in two rooms and broke
    the hand-hold: Joan stayed in the Great Hall, "walked-off". -> the plan
    the move hook finishes (`party=`), or None with no resolver configured
    (probes: the hook then judges and carries by itself, as before)."""
    plan = None
    if _party_resolve is not None and old_node and old_node != new_node:
        try:
            plan = _party_resolve(old_node, new_node, following_lead,
                                  from_room=from_room,
                                  **({"first_to": first_to} if first_to else {}),
                                  # every door of a 3+ room walk (R3 SHOULD)
                                  **({"path": list(path)} if path else {}))
        except Exception as exc:
            print(f"[move] party judgement skipped: {exc}")
            plan = None
    carried = [c for c in ((plan or {}).get("carried") or []) if c != pid]
    moves = {pid: new_node, **{c: new_node for c in carried}}
    try:
        from db import infant_care as _ic_pc
        _cm = _ic_pc.all_carried(_conn)
        for _iid, _cid in _cm.items():
            if _cid in moves:
                moves[_iid] = new_node
    except Exception:
        pass
    olds = {}
    try:
        from db import idle_engine as _ie_pc
        olds = _ie_pc.party_place(_get_locations(), moves)
    except Exception as exc:
        print(f"[move] party place fell back: {exc}")
        _get_locations().update(moves)
    _write_both(pid, new_node, old=old_node)
    for c in carried:
        _room_changed(c, olds.get(c), new_node, arrival=True, stay=True)
    return plan


def _clock_now():
    row = _one("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not row:
        return None, 0
    return row[0], (row[1] if row[1] is not None else 0)


def castle_link(node_id):
    """(PLAN_CT2 T4b) {"town_id", "fort_id", "feat"} when `node_id` is a town that draws its castle, or that castle's
    fort (generate_on_demand.castle_link), else None. Never raises: a read that fails is no link."""
    try:
        from db import generate_on_demand as _god
        return _god.castle_link(_conn, node_id)
    except Exception:
        return None


# THE GROUND A SCENE DRAWS (w1 gate; PLAN_CT2 T4b/T7b, PLAN_SALLY D3): the castle a town draws (its fort a place of its
# own) and an estate's hamlet are walked onto from that scene, never travelled to - the lord stays LOCATED_IN the scene's
# node, his pose ref that node, in its metres (HUDBar.gotoNav: "a fort pose means nothing in the town"; the sally's ward
# latch reads keep -> town). A walk or a lead bound for one ARRIVES when he stands on it: in the castle's ward or at its
# gate (where a guide to it stops), by the hamlet's lane or a cottage. SettlementTier.onDrawn is the client's twin.
WARD_GATE_M = 6.0
HAMLET_NEAR_M = 20.0
_drawn_pairs = set()     # (node, dest) pairs found drawn: a memory-only read (idle_engine._arrived_of runs mid-turn)


def _is_town_market_dest(node_id, dest_id):
    """True when `dest_id` names `node_id`'s open-air Market (its Market Ground
    Room, its Market Structure, or 'lot:<i>' naming its Market lot)."""
    if not node_id or not dest_id or node_id == dest_id:
        return False
    s = str(dest_id)
    if s.startswith("lot:") and s[4:].isdigit():
        from db import generate_on_demand as _god_m, street_crowd as _sc_m
        blds = (_god_m.load_cached_layout(node_id) or {}).get("buildings") or []
        idx = int(s[4:])
        if 0 <= idx < len(blds):
            return bool(_sc_m._MARKET_RE.search(str((blds[idx] or {}).get("name") or "")))
        return False
    t = node_type(dest_id)
    if t == "Room":
        return _town_grounds_of(dest_id) == node_id
    if t == "Structure":
        mg = entrance_room_of(dest_id)
        if mg and _town_grounds_of(mg) == node_id:
            return True
        from db import trade_engine as _te_m
        return _te_m._market_town_of(_conn, dest_id) == node_id
    return False


def on_drawn_ground(node_id, dest_id, x, z):
    """Does (x, z), in `node_id`'s metres, stand on `dest_id` - ground `node_id`'s scene draws (above)? Never raises."""
    if not node_id or not dest_id or node_id == dest_id or x is None or z is None:
        return False
    try:
        x, z = float(x), float(z)
        from db import estate as _est_dg
        if dest_id == _est_dg.hamlet_place_id(node_id):
            ham = (_est_dg.load_layout(node_id) or {}).get("hamlet") or {}
            if ham.get("place_id") != dest_id:
                return False
            _drawn_pairs.add((node_id, dest_id))
            lane = [(float(p[0]), float(p[1])) for p in (ham.get("lane") or {}).get("pts") or []]
            spots = lane + [(float(q["x"]), float(q["z"])) for q in ham.get("lots") or [] if "x" in q and "z" in q]
            if any(math.hypot(x - a, z - b) <= HAMLET_NEAR_M for a, b in spots):
                return True
            for (ax, az), (bx, bz) in zip(lane, lane[1:]):
                dx, dz = bx - ax, bz - az
                t = max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / ((dx * dx + dz * dz) or 1.0)))
                if math.hypot(x - ax - t * dx, z - az - t * dz) <= HAMLET_NEAR_M:
                    return True
            return False
        if _is_town_market_dest(node_id, dest_id):
            _drawn_pairs.add((node_id, dest_id))
            if node_type(dest_id) == "Structure":
                _mg_dg = entrance_room_of(dest_id)
                if _mg_dg:
                    _drawn_pairs.add((_mg_dg, dest_id))
            from db import generate_on_demand as _god_dg, street_crowd as _sc_dg
            lay = _god_dg.load_cached_layout(node_id)
            if not lay:
                return False
            return _sc_dg.plan_for(node_id, lay).on_market(x, z)
        link = castle_link(node_id)
        if not link or link.get("town_id") != node_id or link.get("fort_id") != dest_id:
            return False
        _drawn_pairs.add((node_id, dest_id))
        feat = link.get("feat") or {}
        gate = feat.get("gate") or feat.get("street_end")
        if (isinstance(gate, (list, tuple)) and len(gate) >= 2
                and math.hypot(x - float(gate[0]), z - float(gate[1])) <= WARD_GATE_M):
            return True
        poly = feat.get("poly") or []
        from db.castle_plan import _point_in_poly
        return len(poly) >= 3 and _point_in_poly(x, z, [(float(p[0]), float(p[1])) for p in poly])
    except Exception as exc:
        print(f"[move] drawn ground unread for {node_id} -> {dest_id}: {exc}")
        return False


def lord_on_drawn(node_id, dest_id):
    """The lord stands on `dest_id`, ground `node_id`'s scene draws: located on `node_id`, his pose pinned there (its
    ref, its metres) on that ground (on_drawn_ground). Never raises."""
    if not node_id or not dest_id or node_id == dest_id or _conn is None:
        return False
    try:
        pid = player_id()
        if not pid or _get_locations is None or _get_locations().get(pid) != node_id:
            return False
        from db.pose_store import get_pose
        pose = get_pose(_conn, pid) or {}
        return pose.get("ref") == node_id and on_drawn_ground(node_id, dest_id, pose.get("x"), pose.get("z"))
    except Exception:
        return False


def castle_embedded(ids_a, ids_b):
    """True when one outdoor node of `ids_a` and one of `ids_b` are a town and the castle it draws (castle_link)."""
    for a in ids_a:
        link = castle_link(a)
        if link is not None and (set(ids_b) & {link["town_id"], link["fort_id"]}):
            return True
    return False


def _reach_ok(old_node, new_node):
    """Permissive walk-distance law: same containment line, or a shared
    outdoor place (settlement/village/fort). Wilderness (no outdoor
    ancestor on either side) is allowed — POIs and roads police
    themselves. Cross-settlement rooms are a journey, not a walk."""
    if not old_node:
        return True
    anc_old = ancestry(old_node)
    anc_new = ancestry(new_node)
    if new_node in anc_old or old_node in anc_new:
        return True
    def _out_anc(anc):
        return {grounds_of(n) or n if t == "Hamlet" else n
                for n in anc for t in (node_type(n),) if t in OUTDOOR_TYPES or t == "Hamlet"}
    out_old, out_new = _out_anc(anc_old), _out_anc(anc_new)
    if not out_old or not out_new:
        return True
    if out_old & out_new:
        return True
    # (PLAN_CT2 T4b) a town that draws its castle (a T2 layout) and that castle's fort are ONE outdoor place: the
    # walk from the town's gate to the keep door is no journey (it was a 409 the moment the scene drew the keep)
    if castle_embedded(out_old, out_new):
        return True
    print(f"[move] too far: {old_node} {anc_old} -> {new_node} {anc_new}")
    return False


ROOM_PATH_CAP = 32        # BFS bound for a single walk across a building.
# A 130-room castle has walks longer than 12 doors and an empty path aborted
# the walk; mirrored in game/src/tiers/InteriorTier.ts:111.


def room_path(from_room, to_room, cap=ROOM_PATH_CAP):
    """Every room to step through, in order — excluding `from`, including `to`.

    The server's mirror of the client's roomPath. Empty when the two are not
    connected by doors within `cap` hops (a journey, not a walk).
    """
    if not from_room or not to_room or from_room == to_room:
        return []
    try:
        from db import sneak_state
        parent = {from_room: None}
        frontier = [from_room]
        for _depth in range(cap + 1):
            nxt = []
            for r in frontier:
                for adj in sneak_state._adjacent_rooms(_conn, r):
                    if adj in parent:
                        continue
                    parent[adj] = r
                    if adj == to_room:
                        chain = [adj]
                        while parent[chain[-1]] is not None:
                            chain.append(parent[chain[-1]])
                        chain.reverse()
                        return chain[1:]      # drop `from_room`
                    nxt.append(adj)
            if not nxt:
                break
            frontier = nxt
    except Exception as exc:
        print(f"[move] room_path failed: {exc}")
    return []


def _lot_slot(place_id, near_node):
    """If `place_id` is `'lot:<idx>'`, return the matching building slot dict on
    the outdoor place of `near_node` (or its linked town), else None."""
    s = str(place_id or "")
    if not (s.startswith("lot:") and s[4:].isdigit()):
        return None
    idx = int(s[4:])
    try:
        from db import location_chain as _lc
        from db import generate_on_demand as _god
        pl = _lc.place_of_location(_conn, near_node)
        if not pl:
            return None
        cand_places = [pl]
        link = castle_link(pl)
        if isinstance(link, dict) and link.get("town_id") and link["town_id"] not in cand_places:
            cand_places.append(link["town_id"])
        for p in cand_places:
            lay = _god.load_cached_layout(p) or {}
            blds = lay.get("buildings") or []
            if 0 <= idx < len(blds):
                slot = blds[idx]
                if str((slot or {}).get("plot_state") or "").lower() not in (
                        "ruin", "fallen", "burnt", "empty", "spare", "building", "abandoned"):
                    return slot
    except Exception:
        return None
    return None


def walk_reachable(from_node, to_node, cid=None, locations=None):
    """(on-foot P1.2b, R15) Place-aware walk reachability for mid-talk walk
    proposals: Room-to-Room via room_path, plus town/village/fort ids ('Step
    outside'), Structure / 'lot:i' ids ('Enter'), and cross-building walks on
    one ground via location_chain + idle_engine.threshold_step."""
    if not from_node or not to_node or from_node == to_node or _conn is None:
        return False
    locs = locations if locations is not None else (_get_locations() if _get_locations else {})
    who = cid or player_id()
    s_to = str(to_node)
    if s_to.startswith("lot:"):
        slot = _lot_slot(s_to, from_node)
        if slot is None:
            return False
        if node_type(from_node) == "Room":
            from db import idle_engine as _ie_wr
            from db import location_chain as _lc_wr
            pl = _lc_wr.place_of_location(_conn, from_node)
            if not pl:
                return False
            if _ie_wr.threshold_step(_conn, who, from_node, pl, locs) is None:
                if pl not in ancestry(from_node):
                    return False
                try:
                    from db import drama_engine as _de_wr
                    if _ie_wr._held_inside(_conn, who, from_node, pl, None, locs,
                                           _de_wr.now_abs(_conn)):
                        return False
                except Exception:
                    pass
        return True
    t_to = node_type(to_node)
    if t_to is None:
        return False
    t_from = node_type(from_node)
    if t_from == "Room" and t_to == "Room" and room_path(from_node, to_node):
        return True
    if t_to == "Structure" and to_node in ancestry(from_node):
        return False
    from db import location_chain as _lc_wr
    if not (_lc_wr.with_each_other(_conn, from_node, to_node)
            or to_node in ancestry(from_node)
            or from_node in ancestry(to_node)):
        return False
    from db import idle_engine as _ie_wr
    if _ie_wr.threshold_step(_conn, who, from_node, to_node, locs) is not None:
        return True
    if t_from == "Room" and t_to in OUTDOOR_TYPES and to_node in ancestry(from_node):
        try:
            from db import drama_engine as _de_wr
            if _ie_wr._held_inside(_conn, who, from_node, to_node, None, locs,
                                   _de_wr.now_abs(_conn)):
                return False
        except Exception:
            pass
        return True
    return False


def _crosses_floor(a, b):
    """Do these two rooms sit on different storeys?

    A stair leg is never animated — the far floor is hidden, so the client cuts
    at the stairwell door rather than walking it — which means its metres never
    reach the odometer and must be charged here instead.
    """
    if not a or not b or a == b:
        return False
    try:
        rows = _rows(
            "MATCH (r:LocationNode) WHERE r.id IN [$a, $b] "
            "RETURN r.id, r.z_level", {"a": a, "b": b})
        levels = {r[0]: (r[1] if r[1] is not None else 0) for r in rows}
        if len(levels) < 2:
            return False
        return levels.get(a) != levels.get(b)
    except Exception:
        return False


def _ring_gone(pid, a, b, now_abs):
    """A LOCKED door the lord's stolen ring would have opened: he reaches for his
    keys and finds them gone (db/key_deeds.notice_ring_gone; inn-arrival W2c). The
    narration line, or None. Never raises."""
    if not (pid and a and b):
        return None
    try:
        from db import key_deeds
        return key_deeds.notice_ring_gone(_conn, pid, now_abs, door=(a, b))
    except Exception as exc:
        print(f"[move] ring notice skipped: {exc}")
        return None


def _walk_thresholds(pid, old_node, path, now_abs, locs, trespass=False,
                     trespassed=None):
    """Walk `path` door by door, stopping at the first the player may not pass.

    Returns (reached, blocked). `reached` is the last room actually entered
    (old_node when the very first door refuses); `blocked` describes the door
    that stopped them, or None if the whole path was open.

    This closes a real hole: the reach law is permissive, so any room sharing a
    containment line was ONE travel call away, and door_locks was consulted
    only about the DESTINATION. A player could walk through two barred doors to
    reach an unbarred room. Now every threshold on the way is asked.

    `trespass` (doors epic WP3): the player chose "Go in anyway" — a PRIVACY
    refusal is walked through; a bar or a lock still stops him. Each door so
    crossed is appended to `trespassed` as (from_room, room) so the caller can
    roll who saw him go in.
    """
    from db import door_locks
    from db import idle_engine as _ie_wt
    leaders = list(_ie_wt.player_leaders())
    reached = old_node
    for room in path:
        kind = None
        try:
            # from_room is LOAD-BEARING: without it door_state infers the
            # walker's room from `locations`, which stays at the START for
            # every hop — so a bolt two doors along was asked about as if the
            # player stood next to it, found no shared door, and passed. Each
            # threshold must be asked about as the pair it actually is.
            #
            # THE POINT OF BEING LED (Phase 2): a page with the keep's keys
            # walking his lord into a room the lord cannot open is not an edge
            # case — it is the reason the mechanic exists. While a lead is live,
            # the party passes where the LEADER may pass.
            allowed, narr, can_knock, kind = door_locks.door_verdict(
                _conn, {"id": pid}, room, now_abs, locations=locs,
                from_room=reached)
            if not allowed and leaders:
                for _lid in leaders:
                    # ...but only ALONG HIS WAY. A leader's keys admit the lord
                    # to the room he is being taken to and the steps that reach
                    # it — not to every bolted door in the keep for as long as
                    # the walk lasts. Otherwise "take me to the kitchen" is a
                    # ring of keys: ask for somewhere harmless, then stroll into
                    # the undercroft on your guide's authority.
                    _lnote = _ie_wt._note(_lid).get("lead") or {}
                    _ldest = _lnote.get("dest")
                    if _ldest:
                        _lstep = _ie_wt._first_step(_conn, reached, _ldest)
                        if room != _ldest and room != _lstep:
                            continue
                    _l_allowed, _l_narr, _l_ck = door_locks.door_state(
                        _conn, {"id": _lid}, room, now_abs, locations=locs,
                        from_room=reached)
                    if _l_allowed:
                        allowed = True
                        break
        except Exception as exc:
            # FAIL-OPEN, exactly as the single-door check always has: a broken
            # oracle must never bar a door.
            print(f"[move] threshold check skipped for {room}: {exc}")
            allowed, narr, can_knock, kind = True, None, False, None
        if not allowed and trespass and kind == door_locks.PRIVACY:
            # Manners, not wood: he chose to go in anyway (WP3).
            allowed = True
            if trespassed is not None:
                trespassed.append((reached, room))
        if not allowed:
            if leaders:
                for _lid in leaders:
                    try:
                        _ldest_name = ((_ie_wt._note(_lid).get("lead") or {}).get("dest_name") or "")
                        _note_text = f"The way to the {_ldest_name} was barred; so be it." if _ldest_name else "The way was barred; so be it."
                        _ie_wt._end_lead(_conn, _lid, now_abs, note=_note_text)
                    except Exception as _lexc:
                        print(f"[move] barred lead end skipped: {_lexc}")
            if kind == door_locks.LOCK:
                narr = _ring_gone(pid, reached, room, now_abs) or narr
            return reached, {"room_id": room,
                             "narration": narr or "The door is barred.",
                             "can_knock": bool(can_knock),
                             "kind": kind,
                             "can_trespass": kind == door_locks.PRIVACY}
        reached = room
    return reached, None


def will_refuse_at_origin(target_id, *, trespass=False, hidden=None):
    """READ ONLY: would move_player(target_id, trespass=...) (lock "check")
    leave the player standing where he is - a missing target (404), too far
    (409), the very first door refused (423), or a no-op? The fight's flight
    asks before it flees (L2133): a walk that goes nowhere is no flight.

    Mirrors move_player's rules: the Structure-around-him rewrite, reach,
    and the first threshold as move_player / _walk_thresholds judge it
    (door_verdict, a live guide's keys along his way, PRIVACY passed on
    `trespass`). Ends no lead, appends nothing. A target that would have to
    be MADE to be resolved (a biome point, a landmark without its host)
    answers False: unknown, so the caller keeps its old behaviour."""
    pid = player_id()
    old_node = _get_locations().get(pid) or player_node()
    if (old_node and target_id != old_node
            and node_type(target_id) == "Structure"
            and target_id in set(ancestry(old_node))):
        return True                                   # the no-op rewrite
    t = node_type(target_id)
    if t is None or _is_hidden_target(target_id, t, hidden=hidden):
        return True                                   # MoveTargetMissing
    from db import open_country
    if t in open_country.BIOMES or t == "Crossing":
        return False
    if t == "Structure":
        if open_country.needs_host(_conn, target_id):
            return False
        new_node, n_type = entrance_room_of(target_id), "Room"
        if new_node is None:
            return True                               # MoveTargetMissing
    else:
        new_node, n_type = target_id, t
    if n_type == "Room":
        tg = _town_grounds_of(new_node)
        if tg:
            new_node, n_type = tg, node_type(tg)
    if new_node == old_node:
        return True                                   # the idempotent no-op
    if not _reach_ok(old_node, new_node):
        return True                                   # MoveTooFar
    first = new_node
    from_room = None
    if n_type == "Room" and old_node and node_type(old_node) == "Room":
        path = room_path(old_node, new_node)
        if len(path) > 1:
            first, from_room = path[0], old_node      # _walk_thresholds' first door
    from db import door_locks
    from db import drama_engine as _de
    from db import idle_engine as _ie_wr
    locs = _get_locations()
    now_abs = _de.now_abs(_conn)
    leaders = list(_ie_wr.player_leaders())
    try:
        allowed, _narr, _ck, kind = door_locks.door_verdict(
            _conn, {"id": pid}, first, now_abs, locations=locs,
            from_room=from_room)
        if not allowed and leaders:
            _here = from_room or locs.get(pid)
            for _lid in leaders:
                _lnote = _ie_wr._note(_lid).get("lead") or {}
                _ldest = _lnote.get("dest")
                if _ldest:
                    _lstep = (_ie_wr._first_step(_conn, _here, _ldest)
                              if _here else None)
                    if first != _ldest and first != _lstep:
                        continue
                _l_ok, _l_n, _l_ck = door_locks.door_state(
                    _conn, {"id": _lid}, first, now_abs, locations=locs,
                    from_room=from_room)
                if _l_ok:
                    allowed = True
                    break
    except Exception as exc:
        print(f"[move] refusal read skipped: {exc}")
        return False                                  # move_player fails open
    if not allowed and trespass and kind == door_locks.PRIVACY:
        allowed = True
    return not allowed


def _pin_street_pose(pid, new_node, old_struct, old_node=None, street_xz=None,
                     at_market=False):
    """(on-foot P1.2b, S2.8) Stepping out onto an outdoor node: pin the lord's
    street pose (caller's (x, z) if given, else the building door's street stand
    point, or the market square centre when `at_market` is set) BEFORE
    _parley_hook enters _earshot_scope, so stepping outside never runs earshot
    unplaced."""
    if not pid or not new_node or _conn is None:
        return
    try:
        pt = None
        if (isinstance(street_xz, (tuple, list)) and len(street_xz) == 2
                and isinstance(street_xz[0], (int, float))
                and isinstance(street_xz[1], (int, float))):
            pt = (float(street_xz[0]), float(street_xz[1]))
        if pt is None:
            from db import generate_on_demand as _god_sp
            from db.street_crowd import StreetPlan
            link = None if at_market else castle_link(new_node)
            in_town_frame = isinstance(link, dict) and link.get("town_id") == new_node
            if not at_market and old_struct and in_town_frame:
                cd = _god_sp.castle_door_of(_conn, link, old_struct)
                raw = (cd.get("stand") or cd.get("sill")) if isinstance(cd, dict) else None
                if isinstance(raw, (tuple, list)) and len(raw) >= 2:
                    pt = (float(raw[0]), float(raw[1]))
            lay = _god_sp.load_cached_layout(new_node)
            plan = StreetPlan(lay) if lay else None
            if not at_market and pt is None and old_struct and plan is not None:
                d = plan.doors.get(old_struct)
                if d is not None:
                    pt = ((float(d[0]) + float(d[2]) * 1.5,
                           float(d[1]) + float(d[3]) * 1.5)
                          if len(d) >= 4 else (float(d[0]), float(d[1])))
            if not at_market and pt is None and old_node and in_town_frame and old_node == link.get("fort_id"):
                kd = (link.get("feat") or {}).get("keep_door") or {}
                raw = kd.get("stand") or kd.get("sill")
                if isinstance(raw, (tuple, list)) and len(raw) >= 2:
                    pt = (float(raw[0]), float(raw[1]))
            if pt is None and plan is not None:
                sc = plan.square_centre()
                if sc is not None:
                    pt = (float(sc[0]), float(sc[1]))
        if pt is None:
            return
        from db.pose_store import get_pose, set_pose
        cur = get_pose(_conn, pid) or {}
        set_pose(_conn, pid, {**cur, "kind": "settlement", "ref": new_node,
                              "x": pt[0], "z": pt[1], "station": None})
    except Exception as exc:
        print(f"[move] street pose pin skipped for {new_node}: {exc}")


def move_player(target_id, *, charge_minutes=True, run_schedule=True,
                lock="check", validate_reach=True, run_parley=True,
                events=None, reason="walk", trespass=False, hidden=None,
                street_xz=None):
    """THE move primitive — side effects in exactly today's travel order.

    Returns {room_id, old_node, node_type, resolved_from, minutes, date,
    time, parley_kept, noop, events, blocked, trespass, trespassed}.

    `trespass` (doors epic WP3): the player picked "Go in anyway" on a
    privacy refusal. A PRIVACY refusal is then walked through; any other
    kind (bar, night-bar, lock) still raises MoveBarred. A walk that did
    cross one returns trespass=True and `trespassed` = [{from, room}] so the
    caller runs the notice roll (sneak_state.trespass_noticed).
    """
    events = events if events is not None else []
    trespassed = []
    pid = player_id()
    locs = _get_locations()
    old_node = locs.get(pid)

    # ENTERING A BUILDING YOU ARE ALREADY IN IS NOT A WALK. resolve_target
    # sends a Structure to its entrance hall, which is the right answer when
    # you walk up to the door and the wrong one when the target is the
    # building already around you. The client re-enters the structure on every
    # tier descent, so LOADING A SAVE walked the lord out of the room he saved
    # in, down to the great hall, and charged him the minutes for it — the
    # save said council chamber and the game opened in the great hall, every
    # time. Aim him at where he stands and the idempotent branch below owns
    # the rest (including the parley peek), rather than a second no-op path.
    # `locs` is seeded LAZILY and the tier descent calls this before anything
    # has read a room, so on a fresh load the dict is empty and old_node is
    # None — which is exactly the moment this guard has to work. player_node()
    # is the authoritative answer (it falls back to the LOCATED_IN edge, and
    # heals if there is none).
    _rewritten_from = None
    _standing = old_node or player_node()
    if old_node is None:
        # A COLD DICT (bugs-1124 P2 leftover): an unknown old room made
        # _party_cross skip the party judgement - the old split write (the
        # lord moved, his company after). He stands where player_node says.
        old_node = _standing
    if (_standing and target_id != _standing
            and node_type(target_id) == "Structure"
            and target_id in set(ancestry(_standing))):
        _rewritten_from = target_id
        target_id = _standing
        old_node = _standing

    try:
        new_node, n_type, resolved_from = resolve_target(target_id, hidden=hidden)
    except MoveTargetMissing:
        if _rewritten_from is not None:
            raise MoveTargetMissing(f"no such place: {_rewritten_from}")
        raise

    _at_market = bool(resolved_from and n_type in ("Settlement", "Village"))

    # IDEMPOTENT no-op: already standing there. No clock, no door law, no
    # side effects — this is what makes a client presence-resync always
    # safe to issue (it can never yank you anywhere).
    if new_node == old_node:
        if n_type in OUTDOOR_TYPES and (street_xz is not None or _at_market):
            _pin_street_pose(pid, new_node, None, old_node=old_node,
                             street_xz=street_xz, at_market=_at_market)
        d, t = _clock_now()
        kept = False
        if run_parley and _parley_hook is not None:
            try:
                kept = bool(_parley_hook(old_node, new_node, n_type, events,
                                         noop=True))
            except Exception as exc:
                print(f"[move] parley peek skipped: {exc}")
        return {"room_id": new_node, "old_node": old_node,
                "node_type": n_type, "resolved_from": resolved_from,
                "minutes": 0, "date": d, "time": t, "parley_kept": kept,
                "noop": True, "events": events}

    if validate_reach and not _reach_ok(old_node, new_node):
        raise MoveTooFar("Too far to walk — plan a journey.")

    # The door law. FAIL-OPEN on oracle errors, exactly as today — a broken
    # lock check must never bar the door (main.py's travel comment).
    from db import door_locks
    from db import drama_engine as _de
    now_abs = _de.now_abs(_conn)
    if lock == "grant":
        try:
            door_locks._grant(pid, new_node, now_abs)
        except Exception as exc:
            print(f"[move] door grant skipped: {exc}")
    blocked = None
    walked_path = []
    if lock == "check":
        # Room to room within reach: ask EVERY threshold on the way, not just
        # the destination's. A walk that meets a barred door stops at the near
        # side of it and says so — the player then knocks, listens, or turns
        # back, exactly as they would at an adjacent one.
        if n_type == "Room" and old_node and node_type(old_node) == "Room":
            walked_path = room_path(old_node, new_node)
        if len(walked_path) > 1:
            reached, blocked = _walk_thresholds(pid, old_node, walked_path,
                                                now_abs, locs,
                                                trespass=trespass,
                                                trespassed=trespassed)
            if blocked and reached == old_node:
                # Barred at the very first door: nothing was walked, so this is
                # the same refusal an adjacent barred room has always raised.
                raise MoveBarred(blocked["narration"], blocked["can_knock"],
                                 blocked["room_id"], kind=blocked.get("kind"))
            if blocked:
                print(f"[move] stopped at {blocked['room_id']}: "
                      f"{blocked['narration']}")
                new_node = reached
                walked_path = walked_path[:walked_path.index(
                    blocked["room_id"])]
        else:
            from db import idle_engine as _ie_m
            leaders = list(_ie_m.player_leaders())
            kind = None
            try:
                allowed, narr, can_knock, kind = door_locks.door_verdict(
                    _conn, {"id": pid}, new_node, now_abs, locations=locs)
                if not allowed and leaders:
                    _here = locs.get(pid)
                    for _lid in leaders:
                        # Along his way only — see _walk_thresholds. A guide's
                        # keys are not the lord's for the duration of a walk.
                        _lnote = _ie_m._note(_lid).get("lead") or {}
                        _ldest = _lnote.get("dest")
                        if _ldest:
                            _lstep = ((_ie_m._first_step(_conn, _here, _ldest)
                                       or _ie_m.threshold_step(
                                           _conn, _lid, _here, _ldest, locs, now_abs))
                                      if _here else None)
                            if (new_node != _ldest and new_node != _lstep
                                    and not _ie_m.at_lead_dest(_conn, new_node, _ldest)):
                                continue
                        _l_allowed, _l_narr, _l_ck = door_locks.door_state(
                            _conn, {"id": _lid}, new_node, now_abs, locations=locs)
                        if _l_allowed:
                            allowed = True
                            break
            except Exception as lock_exc:
                print(f"[move] lock check skipped: {lock_exc}")
                allowed, narr, can_knock, kind = True, None, False, None
            if not allowed and trespass and kind == door_locks.PRIVACY:
                # Manners, not wood: he chose to go in anyway (WP3).
                allowed = True
                trespassed.append((old_node, new_node))
            if not allowed:
                if leaders:
                    for _lid in leaders:
                        try:
                            _ldest_name = ((_ie_m._note(_lid).get("lead") or {}).get("dest_name") or "")
                            _note_text = f"The way to the {_ldest_name} was barred; so be it." if _ldest_name else "The way was barred; so be it."
                            _ie_m._end_lead(_conn, _lid, now_abs, note=_note_text)
                        except Exception:
                            pass
                if kind == door_locks.LOCK:
                    narr = _ring_gone(pid, locs.get(pid), new_node, now_abs) or narr
                raise MoveBarred(narr or "The door is barred.", can_knock,
                                 new_node, kind=kind)

    old_struct = structure_of(old_node) if old_node else None

    # You cannot pass wood without drawing your own bolt (The Stage M2): a
    # door the walker bolted from THEIR side unbolts as they go through it.
    # A far-side bolt never reaches here — door_state refused it above.
    #
    # Every threshold on the way, not just the last: a multi-room walk passes
    # through each of them. Each door that had to be WORKED — drawn open,
    # unbarred — is a real beat and is what the clock charges for; an open
    # doorway costs only the metres walked through it, which the client's
    # odometer already billed.
    worked_doors = 0
    try:
        from db import door_state as _overlay
        legs = walked_path if walked_path else ([new_node] if old_node else [])
        prev = old_node
        for leg in legs:
            if not prev:
                break
            _entry = _overlay.get(_conn, prev, leg, now_abs)
            if _entry and _entry.get("state") in ("bolted", "shut"):
                if _entry.get("side") == _overlay._room_key(_conn, prev):
                    _overlay.clear(_conn, prev, leg)
                worked_doors += 1
            prev = leg
        # The room's bars (his bar-all) hold only while he stands in it.
        if old_node and old_node != new_node:
            _overlay.lift_room_bars(_conn, old_node)
    except Exception as exc:
        print(f"[move] bolt draw skipped: {exc}")

    # A STOLEN KEY TURNED (FX-A; inn-arrival plan 2c: "using one is a housebreak deed"): a
    # locked door on the way that he passed on a key stolen from its owner, and no lawful key
    # or title of his own, is the `housebreak` deed (key_deeds.stolen_key_entry: once per door
    # per day). Only a walk the door law judged ("check") and no guide's keys opening it.
    if lock == "check":
        try:
            from db import idle_engine as _ie_hb
            if not list(_ie_hb.player_leaders()):
                from db import key_deeds as _kd_hb
                _prev_hb = old_node
                for _leg_hb in (walked_path if walked_path else ([new_node] if old_node else [])):
                    if _prev_hb:
                        _kd_hb.stolen_key_entry(_conn, pid, _prev_hb, _leg_hb, now_abs,
                                                locations=locs)
                    _prev_hb = _leg_hb
        except Exception as exc:
            print(f"[move] stolen-key deed skipped: {exc}")

    # _led (the crossing floor below) is read BEFORE the write: after it the
    # pass, and then the hook, may end the very lead that is paying.
    _led = False
    try:
        from db import idle_engine as _ie_mv
        _led = bool(_ie_mv.player_leaders() or _ie_mv.player_tails())
    except Exception:
        _led = False

    # THE WRITE — both stores, always together, and his company WITH him
    # (bugs-1124 P2): nothing that runs after this sees a split party.
    _party = None
    if run_parley:
        # the near side of the FINAL door: a multi-room walk crosses its last
        # threshold from walked_path[-2] (bugs-1124 round 2, P2)
        _party = _party_cross(pid, old_node, new_node,
                              from_room=(walked_path[-2] if len(walked_path) > 1 else None),
                              # the FIRST door (old_node -> walked_path[0]): leaving a
                              # locked room is judged there (R3-P2)
                              first_to=(walked_path[0] if len(walked_path) > 1 else None),
                              path=(walked_path if len(walked_path) > 1 else None))
    else:
        _write_both(pid, new_node)
    # Winter coat auto-dressing on indoor <-> outdoor crossings (player honors
    # Settings toggle; companions crossing with them dress sensibly for cold).
    _coat_changed = False
    if old_node and new_node and old_node != new_node:
        try:
            from db import winter_coat as _wc_mv
            if _wc_mv.on_move(_conn, pid, old_node, new_node,
                              is_player=True, now_min=now_abs):
                _coat_changed = True
            for _cc in ((_party or {}).get("carried") or ()):
                if _cc and _cc != pid:
                    _wc_mv.on_move(_conn, _cc, old_node, new_node,
                                   is_player=False, now_min=now_abs)
        except Exception as _wc_exc:
            print(f"[move] winter coat check skipped: {_wc_exc}")
    try:
        from db.idle_engine import _note_sighting as _ns_exit
        for _ocid, _oroom in locs.items():
            if _ocid != pid and _oroom == old_node:
                _ns_exit(_ocid, pid, new_node, now_abs)
    except Exception as _ns_ex:
        print(f"[move] exit sighting skipped: {_ns_ex}")

    # The clock. DISTANCE is what walking costs now — the client's odometer
    # bills the real path, five metres to the minute, WHILE the feet move. So a
    # threshold is no longer an unconditional minute; what a crossing charges
    # is only what the odometer cannot see:
    #
    #   * a door that had to be WORKED (drawn open, unbarred) — a real beat of
    #     opening, passing and letting it fall to;
    #   * a STAIR LEG, because the far floor is hidden and the client cuts at
    #     the stairwell door rather than animating it, so those metres are
    #     never walked on screen and never billed.
    #
    # An open doorway on your own floor is therefore free of itself, and costs
    # exactly the metres you walked through it. (User's call: "flat minute only
    # for barred/closed doors".)
    #
    # write_clock rather than world_clock.advance, deliberately: the pass below
    # must stay under the caller's own run_schedule flag, and splitting them
    # keeps every charge_minutes/run_schedule pairing behaving as it did.
    import world_clock
    stair_legs = 1 if _crosses_floor(old_node, new_node) else 0
    door_minutes = worked_doors * world_clock.MINUTES_PER_WORKED_DOOR
    stair_minutes = stair_legs * world_clock.MINUTES_PER_STAIR_LEG

    # THE CROSSING FLUSHES THE ODOMETER, and never rounds down to nothing.
    #
    # Charging a threshold purely by distance looked right and was wrong in
    # play: the client bills metres in whole 5m quanta, and the walk to the
    # next room is usually shorter than that, so a doorway cost ZERO minutes
    # and the clock did not move at all. Everything paced per game minute then
    # starved — followers never took a step (their lane gates on
    # `now_min <= last_step_min`), hunts and errands froze, and a parley
    # partner who could not follow was dropped by the move hook. Walking the
    # keep, the single commonest thing a player does, stopped the world.
    #
    # So a crossing CONSUMES the carried metres rather than adding to them —
    # no double charge, which was the whole point of billing by distance — and
    # is worth at least one minute, because stepping through a door is a beat
    # and every per-minute lane needs one to move on.
    minutes = 0
    if charge_minutes:
        carry_m = 0.0
        try:
            from db.pose_store import get_pose, set_pose
            _pose = get_pose(_conn, pid) or {}
            carry_m = max(0.0, float(_pose.get("walk_carry_m") or 0.0))
        except Exception as exc:
            print(f"[move] carry read skipped: {exc}")
            _pose = None
        # A doorway is a THRESHOLD, not a journey: it may bill a minute or two
        # of the metres you carried up to it, never the whole backlog. The
        # accumulator can legitimately hold a large surplus — minutes_for_
        # distance caps what ONE report may charge and deliberately keeps the
        # rest — and an uncapped flush turned a 43m stroll into 870 minutes,
        # measured. Bill a little, consume exactly what was billed, and let
        # the remainder go on paying for itself as you walk.
        carried = int(-(-carry_m // world_clock.METRES_PER_MINUTE))  # ceil
        # THE FLOOR IS FOR A LORD WALKING ALONE. A crossing is worth at
        # least a minute because otherwise a sub-5m hop bills nothing, the
        # clock does not move, and every per-minute lane starves — the scar
        # above. But when he is being LED, that minute is a third charge on
        # one walk: his stride already bills through the odometer, and a
        # carried guide is no longer counted afoot by the pulse. Three rooms
        # cost twenty minutes that way. Waive the floor exactly when someone
        # else is already paying, and keep it every other time.
        billed = max(0 if _led else 1,
                     min(world_clock.MINUTES_PER_CROSSING_CAP, carried))
        minutes = billed + door_minutes + stair_minutes
        # A DRUNK OR SPENT LORD WALKS IT SLOWER (needs epic). Same ground,
        # same doors — the BODY is what changed, so the drag is applied to
        # the finished charge rather than folded into the odometer's metres,
        # which the client bills for itself and must keep agreeing with.
        # The carry flush below deliberately still spends only `billed`:
        # he covered the distance, he just took longer over it.
        # PLAYER ONLY — NPC feet are not billed through here at all.
        try:
            from db import temp_traits_engine as _tte_mv
            from db import drama_engine as _de_mv
            _cond = {c.get("trait") for c in _tte_mv.get_active_temp_traits(
                _conn, pid, _de_mv.now_abs(_conn))}
            if _cond & {"Drunk", "Exhausted"}:
                minutes = int(-(-minutes * 3 // 2))   # x1.5, rounded UP
        except Exception as _cex:
            print(f"[move] condition drag skipped: {_cex}")
        if _pose is not None:
            try:
                from db.pose_store import set_pose
                spent = min(carry_m, billed * world_clock.METRES_PER_MINUTE)
                _pose["walk_carry_m"] = max(0.0, carry_m - spent)
                set_pose(_conn, pid, _pose)
            except Exception as exc:
                print(f"[move] carry flush skipped: {exc}")
    if minutes:
        new_date, new_time = world_clock.write_clock(_conn, minutes)
    else:
        new_date, new_time = _clock_now()

    # The household heard the door: /api/room delivers their reaction once.
    try:
        import scene_context
        scene_context.note_arrival(new_node, new_time)
    except Exception as exc:
        print(f"[move] arrival note skipped: {exc}")

    # Time moved, so the household may too — but this pass must be TRULY
    # LLM-free (dispatch_idle=False). It was not: with dispatch on, pump ran
    # npc_scene.advance INLINE (a full two-hander dialogue generation) right
    # here on the move thread, so walking into a room where two souls were
    # mid-talk blocked the whole /api/room/travel response on a ~2.4s LLM turn
    # — minutes if the model was spilling. The scene has its OWN home: the
    # client's real-time /api/idle/pulse drips it forward off the render path
    # (main.idle_pulse -> pump, the tick_engine contract: "a walk must never
    # block on an LLM call; narrations ride out with the NEXT response"). So
    # the move only does the mechanical world-step (feet, errands, doors,
    # pending executes — none gated by dispatch) and returns fast. Its own
    # comment always CLAIMED LLM-free; now it is.
    # And now a bounded lock budget on top of the LLM-free guarantee: even
    # with dispatch off, this pass could still WAIT on idle_engine's pump
    # lock while a pulse held it running npc_scene.advance. Same freeze,
    # entered through the back door. PUMP_WAIT["move"] caps the wait; over
    # budget, the feet lanes sit this crossing out and the next pulse steps
    # them (the lane gate is a comparison, not a counter).
    if run_schedule:
        try:
            import tick_engine
            tick_engine._schedule_pass(
                1, events, dispatch_idle=False,
                lanes_timeout_s=world_clock.PUMP_WAIT["move"])
            events.extend(tick_engine.drain_ambient())
        except Exception as exc:
            print(f"[move] schedule pass skipped: {exc}")

    # Crossing into a different roof: the arrival snapshot — everyone the
    # schedule owes this structure stands at their post BEFORE the client's
    # first roster read (the pop-in fix). AFTER the schedule pass, which
    # would otherwise re-home them out from under the seeding (the same
    # ordering lesson as the outdoor seeding below).
    try:
        new_struct = structure_of(new_node)
        if new_struct and new_struct != old_struct:
            from db import presence_seed
            in_parley = set(_get_parley() or []) if _get_parley else set()
            presence_seed.seed_structure_presence(
                _conn, new_struct, locs, player_id=pid,
                parley_members=in_parley, full=True)
            _d_ke, _tm_ke = _clock_now()
            if _d_ke:
                _hf_ke = (int(_tm_ke or 0) % 1440) / 60.0
                _par_pl = outdoor_of(new_struct)
                if _par_pl:
                    _aw_k = set()
                    try:
                        from db import keep_errands as _ke_mp
                        _aw_k |= _ke_mp.away_cids(_conn, _par_pl, _d_ke, _hf_ke)
                    except Exception:
                        pass
                    try:
                        from db import town_rites as _tr_mp
                        _aw_k |= _tr_mp.away_cids(_conn, _par_pl, _d_ke, _hf_ke)
                    except Exception:
                        pass
                    if _aw_k:
                        from db import door_locks as _dl_mp, idle_engine as _ie_mp
                        _walk_mp = _ie_mp.walking_cids()
                        _now_ke = _d_ke.toordinal() * 1440 + (int(_tm_ke or 0) % 1440)
                        for _ac in (_aw_k - in_parley - _walk_mp):
                            _cur_r = locs.get(_ac)
                            if _cur_r and structure_of(_cur_r) == new_struct and not _dl_mp.sealed_against(_conn, _ac, _cur_r, _now_ke, locs):
                                _ie_mp._pop_room(_conn, locs, _ac)
                try:
                    from db import keep_errands as _ke_sv
                    _ke_sv.seed_visitors(
                        _conn, new_struct, _d_ke, _hf_ke,
                        locations=locs, parley_members=in_parley)
                except Exception:
                    pass
    except Exception as exc:
        print(f"[move] arrival seeding skipped: {exc}")

    # Stepping OUTSIDE: seed a few schedule-resolved folk onto the street
    # so the open air has company worth talking to. Must run AFTER the
    # schedule pass — the castle-bubble pass re-homes household staff into
    # their plan rooms and silently undid any earlier seeding.
    if n_type in OUTDOOR_TYPES:
        seed_street(new_node)   # the place's own budget (castle grounds 20, as ever)
        # Pin the lord's street stand point BEFORE _parley_hook enters
        # _earshot_scope (on-foot P1.2b, S2.8), so stepping outside never runs
        # earshot unplaced.
        _pin_street_pose(pid, new_node, old_struct, old_node=old_node,
                         street_xz=street_xz, at_market=_at_market)
    # Seeding moves souls with no sweep of its own: bookings follow rooms.
    try:
        from db import pose_book as _pb_seed
        _pb_seed.drop_moved_bookings(_conn, locs)
    except Exception as exc:
        print(f"[move] booking sweep skipped: {exc}")

    # The door-swing: sneak senses roll both ways — eyes in the room you
    # entered, ears behind every adjoining door (keyed dice, idempotent).
    try:
        from db import earshot as _ear_sn
        from db import location_chain as _lc_sn
        from db import sneak_state
        sn_fort = _lc_sn.fort_of_location(_conn, new_node)
        sn_rooms = {new_node, *sneak_state._adjacent_rooms(_conn, new_node)}
        _sn_scene = _ear_sn.scene_of(_conn, new_node)
        if _sn_scene is not None:
            sn_rooms |= set(_ear_sn.on_scene_ids(_conn, _sn_scene, locs).values())
        sn_roster = sneak_state.roster_for_rooms(_conn, locs, sn_rooms)
        sneak_state.on_player_move(
            _conn, sn_fort, locs, sn_roster, pid,
            old_node, new_node, _de.now_abs(_conn), events)
    except Exception as exc:
        print(f"[move] sneak senses skipped: {exc}")

    # The lord walks in stark naked: the room's bystanders react (user 11-17).
    # AFTER the presence seeding and the sneak senses above, so the room's
    # people are there and a hidden lord stays unseen (diff review B2).
    try:
        from db import pda_reaction as _pda_b
        _pda_b.react_bare(_conn, pid, _de.now_abs(_conn), locations=_get_locations(),
                          player_id=pid)
    except Exception as _pb_ex:
        print(f"[move] bare reaction skipped: {_pb_ex}")

    # Walk-and-talk or walk-out — main owns the parley globals; the hook
    # carries the conversation across the threshold or closes it (referee,
    # LTM summarization, state clears), verbatim from the old endpoint.
    parley_kept = False
    if run_parley and _parley_hook is not None:
        try:
            _pk = {"party": _party} if _party is not None else {}
            parley_kept = bool(_parley_hook(old_node, new_node, n_type,
                                            events, noop=False, **_pk))
        except Exception as exc:
            print(f"[move] parley hook skipped: {exc}")

    return {"room_id": new_node, "old_node": old_node, "node_type": n_type,
            "resolved_from": resolved_from, "minutes": minutes,
            "date": new_date, "time": new_time, "parley_kept": parley_kept,
            "noop": False, "events": events,
            # The walk stopped short: this door is why, and it is the one the
            # client should raise its affordances at. None on a clear walk.
            "blocked": blocked,
            # A privacy refusal walked through on the player's own choice
            # (WP3): the caller rolls who saw him go in.
            "trespass": bool(trespassed),
            "trespassed": [{"from": a, "room": b} for a, b in trespassed],
            "coat_changed": bool(_coat_changed)}


def _home_fort(pid):
    """The fort the player calls home: around their bed, else the
    Fortification in their capital county."""
    bed = _one("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
               "RETURN r.id", {"id": pid})
    if bed:
        f = _first_of_types(bed[0], ("Fortification",), 6)
        if f:
            return f
    from player_api import primary_seat
    _seat_tid, county_loc = primary_seat(_conn, pid)
    if not county_loc:
        return None
    cap = (county_loc,)
    f = _one("MATCH (c:LocationNode {id: $id})-[:CONTAINS]->(f:LocationNode) "
             "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1",
             {"id": cap[0]})
    return f[0] if f else None


def place_player(node_id, *, clear_pose=False, reason="", hidden=None,
                 carry=None, carry_out=None):
    """Atomic dict+edge placement — NO clock, NO side effects. Boot,
    dev/teleport, journey arrival, instant travel.

    Structure targets obey the arrival law: HOME structure -> its entrance
    hall; another lord's castle -> outside at the fort (grounds gate);
    an ordinary town building -> its settlement (the client walks the
    last yards to the door). Everything else stands where it is told.

    `carry` (an events list; bugs-1124 P2): his company crosses WITH him -
    the party move of move_player, then the move hook's carry-or-close.
    The instant hops and the dev teleport pass it; a flight (fight.py: a
    flight breaks holds) and the ride interrupt (travel_api moves its own
    party_cids) never do.
    """
    pid = player_id()
    t = node_type(node_id)
    if t is None or _is_hidden_target(node_id, t, hidden=hidden):
        raise MoveTargetMissing(f"no such place: {node_id}")
    final = node_id
    from db import open_country
    if t in open_country.BIOMES:
        # a wilderness point: the player stands in its place's room (its landmark
        # host's open ground, else its scene's), never on the point
        final = entrance_room_of(open_country.place_of_point(_conn, node_id)) or node_id
    elif t == "Crossing":
        final = _resolve_crossing_room(node_id, hidden=hidden) or node_id
    elif t == "Room":
        tg = _town_grounds_of(node_id)
        if tg:
            final = tg
    elif t == "Structure":
        if open_country.needs_host(_conn, node_id):          # a built landmark: its open ground first
            open_country.ensure_landmark_host(_conn, node_id)
        # YOU CANNOT ENTER A HOUSE YOU ARE STANDING IN. The arrival law below
        # puts anyone entering their own keep in its entrance hall, which is
        # right when you walk up to the door and wrong the moment the target
        # is the building already around you: the client re-enters the
        # structure whenever it descends the tiers, so LOADING A SAVE walked
        # the lord out of the room he saved in, down to the great hall, and
        # spent two minutes of his day doing it. Standing inside already IS
        # the arrival. (Play: "loading the game started the game in the great
        # hall", from a save taken in the council chamber.)
        here = _get_locations().get(pid)
        if here and here != node_id and node_id in set(ancestry(here)):
            if reason:
                print(f"[move] already inside {node_id} — left at {here} "
                      f"({reason})")
            if carry_out is not None:
                _kept_stay = False
                if carry is not None and _parley_hook is not None:
                    try:
                        _kept_stay = bool(_parley_hook(here, here, node_type(here),
                                                       carry, noop=True))
                    except Exception:
                        pass
                carry_out["parley_kept"] = _kept_stay
            return here
        fort = _first_of_types(node_id, ("Fortification",), 4)
        if fort is not None and fort == _home_fort(pid):
            final = entrance_room_of(node_id) or fort
        elif fort is not None:
            final = fort              # outside the castle gate
        else:
            out = outdoor_of(node_id)
            if out is not None:
                final = out           # at the town building's door(step)
            else:
                final = entrance_room_of(node_id) or node_id  # lone POI keep
    _from = _party = None
    if carry is not None:
        _from = _get_locations().get(pid) or player_node()
        # Room to room, the doors are judged per companion as a walk's are
        # (R3 SHOULD): the final door's near side, the first door, every door
        # between. No door path (a journey, a teleport): judged as before.
        _path_pc = []
        try:
            if _from and _from != final and node_type(_from) == "Room" \
                    and node_type(final) == "Room":
                _path_pc = room_path(_from, final)
        except Exception:
            _path_pc = []
        _party = _party_cross(
            pid, _from, final, following_lead=False,
            from_room=(_path_pc[-2] if len(_path_pc) > 1 else None),
            first_to=(_path_pc[0] if len(_path_pc) > 1 else None),
            path=(_path_pc if len(_path_pc) > 1 else None))
    else:
        _write_both(pid, final)
    if clear_pose:
        try:
            from db.pose_store import clear_pose as _cp
            _cp(_conn, pid)
        except Exception:
            pass
    if reason:
        print(f"[move] placed player at {final} ({reason})")
    # The carry-or-close, only when someone walks with him: a lord who goes
    # alone pays nothing and closes nothing (player_api._carry_party's peek).
    _parley_kept = False
    if carry is not None and _from and _parley_hook is not None:
        try:
            _t = node_type(final)
            if _from != final:
                if _party is not None:
                    if _party.get("walkers"):
                        _parley_kept = bool(_parley_hook(_from, final, _t, carry,
                                                         noop=False, party=_party))
                elif _parley_hook(_from, final, _t, carry, noop=True):
                    _parley_kept = bool(_parley_hook(_from, final, _t, carry,
                                                     noop=False))
            else:
                _parley_kept = bool(_parley_hook(_from, final, _t, carry,
                                                 noop=True))
        except Exception as exc:
            print(f"[move] party carry skipped: {exc}")
    if carry_out is not None:
        carry_out["parley_kept"] = _parley_kept
    return final


def set_npc_live(cid, node_id):
    """NPC LIVE-position write (dict only) — the greppable name for the
    documented fast path (hail co-locate, parley leave_room, ride fallback)."""
    _locs = _get_locations()
    _old = _locs.get(cid)
    _locs[cid] = node_id
    _room_changed(cid, _old, node_id)


def seed_plaza_staff(structure_id, *, only_anchored=False):
    """Put living staff of an open-air town plaza Structure (e.g. Market) onto
    its plaza Room in the live map via `set_npc_live`, so /life draws them at
    once after a lot raise or daytime wake without a second placement path."""
    if not structure_id or _conn is None or _get_locations is None:
        return 0
    mg = entrance_room_of(structure_id)
    sett = _town_grounds_of(mg) if mg else None
    if not mg or not sett:
        return 0
    locs = _get_locations()
    n = 0
    seen = set()
    for (cid,) in _rows(
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $sid}) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id",
        {"sid": structure_id},
    ):
        seen.add(cid)
        cur = locs.get(cid)
        if cur == structure_id or (not only_anchored and cid not in locs):
            set_npc_live(cid, mg)
            n += 1
    if not only_anchored:
        try:
            from db import workplace as _wp_pl
            from db.schedule_model import MARKET_WARDEN_ROLES as _MW_ROLES, resolve_schedule as _rs_pl
        except ImportError:
            _wp_pl = None
        if _wp_pl is not None:
            cands = []
            for w in (_wp_pl.workers_at(_conn, structure_id) or ()):
                cid, roles = w.get("id"), list(w.get("roles") or ())
                rset = set(roles)
                if (not cid or cid in seen or "Player" in rset or "Visiting" in rset
                        or not (rset & _MW_ROLES) or (cid in locs and locs.get(cid) != structure_id)):
                    continue
                cands.append((cid, roles))
            if cands:
                away = set()
                try:
                    from db.journey_runtime import travelling_cids
                    import tick_engine as _te_pl
                    away = travelling_cids(getattr(_te_pl, "_load_journeys", lambda: [])())
                except Exception:
                    pass
                g_row = _rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")
                g_d = g_row[0][0] if (g_row and g_row[0][0]) else None
                g_tm = int(g_row[0][1] if (g_row and g_row[0][1] is not None) else 480)
                today_ord = g_d.toordinal() if g_d else 0
                cand_ids = [c for c, _ in cands]
                blocked = set(away)
                if g_d:
                    try:
                        from db import keep_errands as _ke_pl
                        blocked |= _ke_pl.away_cids(_conn, sett, g_d, (g_tm % 1440) / 60.0)
                    except Exception:
                        pass
                    try:
                        from db import town_rites as _tr_pl
                        blocked |= _tr_pl.away_cids(_conn, sett, g_d, (g_tm % 1440) / 60.0)
                    except Exception:
                        pass
                for cid, gd, outl in _rows(
                    "MATCH (c:Character) WHERE c.id IN $ids "
                    "RETURN c.id, coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false)",
                    {"ids": cand_ids},
                ):
                    if (today_ord and int(gd or 0) > today_ord) or bool(outl):
                        blocked.add(cid)
                try:
                    for (pcid,) in _rows(
                        "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) WHERE c.id IN $ids RETURN DISTINCT c.id",
                        {"ids": cand_ids},
                    ):
                        blocked.add(pcid)
                except Exception:
                    pass
                for cid, roles in cands:
                    if cid in blocked:
                        continue
                    try:
                        sched = _rs_pl(_conn, cid, roles=roles)
                    except Exception:
                        sched = None
                    if ((sched or {}).get("node") or {}).get("id") == sett:
                        set_npc_live(cid, mg)
                        n += 1
    return n


def place_npc(cid, node_id, anchor_id=None):
    """NPC dict + edge write. anchor_id (default: node_id) is the persisted
    anchor — dev/bring anchors at the parent Structure so fort rosters
    enroll the soul."""
    locs = _get_locations()
    _old = locs.get(cid)
    locs[cid] = node_id
    try:
        from db import infant_care as _ic_wb
        _ic_wb.sync_carried_location(_conn, cid, node_id, locations=locs)
    except Exception:
        pass
    _room_changed(cid, _old, node_id)
    anchor = anchor_id or node_id
    _conn.execute(
        "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) "
        "DELETE r", {"id": cid})
    _conn.execute(
        "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
        "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": anchor})


def ensure_player_placed():
    """Boot doctor (R6): the player stands SOMEWHERE REAL, both stores
    agreeing — no 'council_chamber' literal anywhere.

    Edge present -> seed the dict from it. No edge -> their bed's room ->
    their capital keep's entrance -> any capital room -> the first
    Settlement. Heals old worlds on first boot; logs when it does."""
    pid = player_id()
    if pid is None:
        return None
    locs = _get_locations()
    edge = _one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                "(l:LocationNode) RETURN l.id", {"id": pid})
    if edge:
        at = edge[0]
        # An old save whose lord stood IN Market Ground (or another open-air
        # town plaza room): lift him onto the parent Settlement/Village at the
        # market ring so the retired market interior never opens.
        tg = _town_grounds_of(at) or _town_grounds_of(locs.get(pid))
        if tg:
            _write_both(pid, tg)
            _pin_street_pose(pid, tg, None, old_node=at, at_market=True)
            print(f"[move] boot lifted player from open-air room {at} -> {tg}")
            return tg
        locs.setdefault(pid, at)
        return locs[pid]
    target = None
    bed = _one("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
               "RETURN r.id", {"id": pid})
    if bed:
        target = bed[0]
    if target is None:
        fort = _home_fort(pid)
        if fort:
            keep = _one(
                "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->"
                "(s:LocationNode) WHERE s.type = 'Structure' "
                "RETURN s.id ORDER BY s.id LIMIT 1", {"id": fort})
            if keep:
                target = entrance_room_of(keep[0])
            target = target or fort
    if target is None:
        row = _one("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                   "RETURN s.id ORDER BY s.id LIMIT 1")
        target = row[0] if row else None
    if target is None:
        row = _one("MATCH (l:LocationNode) RETURN l.id LIMIT 1")
        target = row[0] if row else None
    if target is not None:
        _write_both(pid, target)
        print(f"[move] boot healed the player's place -> {target}")
    return target
