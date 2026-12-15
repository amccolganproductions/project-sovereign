"""TOWN SERVICES (Living Towns WP-S2): what a lord can BUY or GIVE at the staffed buildings of a town.

Three services, one module, no schema:

  S1  HEALING FOR COIN. A town healer (a Physician of an infirmary, a Barber-Surgeon) tends for a
      fee, paid by the LORD to the healer's own purse (`purse.transfer`, char -> char) BEFORE the
      roll, and kept if the roll botches. The castle's house physician - any healer under a
      Fortification's roof, or one who serves the lord or rode in with him - tends FREE, exactly as
      before (user, 2026-11-11). The door stays `fight_api.post_physician_tend`; this module holds
      the rules it asks: who may be tended (`patient_allowed`), who is household
      (`is_household_healer`), what it costs (`heal_fee`).
  S2  THE BATH. `take_bath` is the whole act, called by `player_api` `/api/player/bath`: valid only
      in a town Bathhouse's "Bathing Hall" with its living keeper (found by LOCATED_IN on the
      Structure - he need not stand in the hall), `BATH_PENCE` a head paid to the KEEPER's purse
      (never `lodging.pay_till`: a Bathhouse has no till, and pay_till would burn the coin), one
      hour spent through `world_clock.advance` FIRST and the bars filled AFTER it (the bars are
      lazy: a fill before the advance is decayed by the very hour it paid for), once a day per
      soul. There is no dirt stat; the bath fills ease and energy and eases a little stress.
  S3  ALMS SEEN. `alms_place` says whether the lord stands at a holy place (a Church, Chapel,
      Cathedral, Monastery, Shrine or Poorhouse structure, or a castle room that is a Chapel);
      `record_alms_deed` writes the PUBLIC `alms` deed once a day when the day's gifts reach
      `ALMS_DEED_FLOOR`, WITNESSED by the written souls standing where the lord stands
      (`deeds.record` does no witness discovery of its own: the witnesses are passed in).
      The coin and the piety stay `religion_mechanics.alms` (the county's folk purse, the day cap).

NO new GameState column and no ALTER: the bath's once-a-day stamp rides a small `baths` key inside
the lodging ledger JSON (`GameState.lodging`, whose own load and save keep unknown keys), holding
only today.
"""
import json

from db import purse
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

# --- S1 ---------------------------------------------------------------------
HEAL_FEE_LIGHT = 6           # pence, a condition of severity <= HEAL_LIGHT_MAX_SEV
HEAL_FEE_SERIOUS = 12        # pence, worse
HEAL_LIGHT_MAX_SEV = 2

# --- S2 ---------------------------------------------------------------------
BATH_PENCE = 2               # a head
BATH_MINUTES = 60
BATH_EASE = 35               # bar points (0..100)
BATH_ENERGY = 10
BATH_STRESS = 6              # stress points taken off
BATH_ROOM_NAME = "Bathing Hall"
BATH_SUBCAT = "Bathhouse"
BATH_KEEPER_ROLE = "Bathhouse Keeper"

# --- S3 ---------------------------------------------------------------------
ALMS_DEED_FLOOR = 12         # pence given in a day before the town notices
ALMS_SEV_CROWN = 60          # 5 shillings
ALMS_SEV_POUND = 240         # 20 shillings
ALMS_HOLY_SUBCATS = ("Church", "Chapel", "Cathedral", "Monastery", "Isolated Monastery",
                     "Hermitage", "Shrine", "Poorhouse")


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _now_abs(conn):
    from db import drama_engine
    return int(drama_engine.now_abs(conn))


def _blob_of(raw):
    try:
        b = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return b if isinstance(b, dict) else {}


def _structure_of(conn, loc_id):
    """(structure id, structure blob dict, the node's own type, name) for a location: the
    node itself when it is a Structure, the Structure above it when it is a Room; ('', {}, type,
    name) elsewhere (a street, a fort, a county)."""
    if not loc_id:
        return "", {}, "", ""
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, coalesce(l.name, ''), "
                     "l.blob", {"id": loc_id})
    if not row:
        return "", {}, "", ""
    ltype, name = row[0] or "", row[1] or ""
    if ltype == "Structure":
        return loc_id, _blob_of(row[2]), ltype, name
    if ltype == "Room":
        up = _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) "
                        "WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id LIMIT 1",
                  {"id": loc_id})
        if up:
            return up[0], _blob_of(up[1]), ltype, name
    return "", {}, ltype, name


# ---------------------------------------------------------------------------
# S1. healing
# ---------------------------------------------------------------------------

def heal_fee(severity):
    """Pence a town healer asks for a visit whose worst untended condition is `severity`."""
    return HEAL_FEE_LIGHT if int(severity or 0) <= HEAL_LIGHT_MAX_SEV else HEAL_FEE_SERIOUS


def company_of(conn, pid):
    """The lord's company: who walks with him (idle_engine.player_company_cids), who rode in with
    him to this place (journey_runtime.lord_company_at), and who serves him. A caller still checks
    the live map for who stands WITH him now."""
    out = set()
    try:
        from db import idle_engine
        out |= set(idle_engine.player_company_cids(pid) or ())
    except Exception:
        pass
    try:
        from db import journey_runtime, location_chain
        locs = None
        try:
            import tick_engine
            locs = tick_engine._get_locations() if tick_engine._get_locations else None
        except Exception:
            locs = None
        lord_loc = (locs or {}).get(pid)
        if not lord_loc:
            row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                             "RETURN l.id ORDER BY l.id LIMIT 1", {"id": pid})
            lord_loc = row[0] if row else None
        place = (location_chain.place_of_location(conn, lord_loc) or lord_loc) if lord_loc else None
        if place:
            out |= set(journey_runtime.lord_company_at(conn, place, locations=locs) or ())
    except Exception:
        pass
    for (cid,) in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.serves_cid, '') = $p "
                              "AND coalesce(c.is_dead, false) = false RETURN c.id", {"p": pid}):
        out.add(cid)
    out.discard(pid)
    return out


def _fort_of(conn, room_id):
    from db import idle_engine
    return idle_engine.fort_of_room(conn, room_id)


def is_household_healer(conn, healer_cid, pid, room_id):
    """True for the healer who tends the lord FREE: one who serves him or rode in with him, or any
    healer under a Fortification's roof (the castle's house physician, as today). A town healer
    in a town building is not."""
    if healer_cid in company_of(conn, pid):
        return True
    return bool(_fort_of(conn, room_id))


def patient_allowed(conn, pid, patient_cid, room_id):
    """Who the lord may have tended: himself; his company; or, under a castle's roof, that
    household (its roster). A stranger in a town room is not his to have tended.
    The caller has already checked that the patient stands in the lord's room."""
    if not patient_cid:
        return False
    if patient_cid == pid:
        return True
    if patient_cid in company_of(conn, pid):
        return True
    # Under a castle's roof, anyone standing in his room - his household, a
    # guest, a prisoner brought before him - as it always was (11-11: the
    # household-roster rule shut out guests and prisoners; not wanted).
    if _fort_of(conn, room_id):
        return True
    return False


# ---------------------------------------------------------------------------
# S2. the bath
# ---------------------------------------------------------------------------

def _lodging_raw(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.lodging, '')")
    data = _blob_of(row[0] if row else "")
    if not isinstance(data.get("bookings"), list):
        data["bookings"] = []        # lodging._load's own shape: keep its ledger valid
    return data


def bathed_today(conn, cid, day_ord):
    """Did `cid` already bathe on `day_ord`? (the stamp: lodging ledger `baths` = {day, cids})."""
    b = _lodging_raw(conn).get("baths") or {}
    return int(b.get("day") or 0) == int(day_ord) and cid in (b.get("cids") or [])


def _stamp_bathed(conn, cids, day_ord):
    data = _lodging_raw(conn)
    b = data.get("baths") or {}
    have = list(b.get("cids") or []) if int(b.get("day") or 0) == int(day_ord) else []
    for c in cids:
        if c not in have:
            have.append(c)
    data["baths"] = {"day": int(day_ord), "cids": have}     # only today survives
    conn.execute("MATCH (g:GameState) SET g.lodging = $s", {"s": json.dumps(data)})


def bathhouse_of(conn, loc_id):
    """(structure id, keeper cid) when `loc_id` is a town Bathhouse's Bathing Hall with a living
    keeper, else (None, reason). The Structure is the one whose blob names `Bathhouse` (a castle's
    own bathhouse room is never one). The keeper is found on the Structure by LOCATED_IN, lowest
    id: he sleeps upstairs a quarter of waking days and need not stand in the hall."""
    if not loc_id:
        return None, "You are not at a bathhouse."
    sid, blob, ltype, name = _structure_of(conn, loc_id)
    if ltype != "Room" or name != BATH_ROOM_NAME or not sid \
            or blob.get("charter_subcategory") != BATH_SUBCAT:
        return None, "There is no bath to be had here."
    keeper = None
    if _wp is not None:
        for w in _wp.workers_at(conn, sid):
            if BATH_KEEPER_ROLE in (w.get("roles") or ()):
                keeper = w["id"]
                break
    if not keeper:
        row = _one(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                         "WHERE coalesce(c.is_dead, false) = false AND $r IN c.roles "
                         "RETURN c.id ORDER BY c.id LIMIT 1",
                   {"s": sid, "r": BATH_KEEPER_ROLE})
        if not row:
            # LOCATED_IN does not nest (Kuzu law 3): a keeper standing in the bath's own room, or a
            # room beneath it, is under the Structure by CONTAINS only (trade_engine._master_of).
            # Fixed-length patterns, one per depth: no variable-length path.
            for pattern in ("(s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode)",
                            "(s:LocationNode {id: $s})-[:CONTAINS]->(:LocationNode)"
                            "-[:CONTAINS]->(r:LocationNode)"):
                row = _one(conn, f"MATCH {pattern}<-[:LOCATED_IN]-(c:Character) "
                                 "WHERE coalesce(c.is_dead, false) = false AND $r IN c.roles "
                                 "RETURN c.id ORDER BY c.id LIMIT 1",
                           {"s": sid, "r": BATH_KEEPER_ROLE})
                if row:
                    break
        keeper = row[0] if row else None
    if not keeper:
        return None, "The baths have no keeper to take your coin."
    return (sid, keeper), ""


def _keeper_closed(conn, keeper, sid):
    """A sentence when the keeper is abed or keeps his holy day, else ''."""
    import world_clock
    from db import trade_engine
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if row and row[0] is not None:
        d = row[0].date() if hasattr(row[0], "date") else row[0]
        minute = 480 if row[1] is None else int(row[1])
        if world_clock.household_night(d, minute):
            return "The baths are shut for the night."
    shut = trade_engine._holy_shut(conn, {"subcat": BATH_SUBCAT, "master": {"cid": keeper},
                                          "structure_id": sid, "name": BATH_SUBCAT})
    return shut or ""


def take_bath(conn, pid, locations, with_cids=()):
    """The bath. `locations` is the live map (cid -> node id). Returns a dict: {"ok": False,
    "reason"} when refused (nothing spent, no clock), else {"ok": True, "paid", "bathers":
    [{"cid","name"}], "minutes", "clock" (world_clock snapshot), "keeper"}. The caller attaches the
    lord's needs payload and the purse after.

    Refused: not in a Bathing Hall of a Bathhouse; no keeper, or he is abed or at his holy day; a
    talk or a fight is live; the lord cannot pay his own 2d. Who bathes: the lord, plus each named
    member of his company standing in the room (`with_cids`), as many as his purse covers, in the
    order named; a soul who bathed today is left out (and if that is the lord, nothing is done)."""
    import world_clock
    from db import affect, fight, needs
    room = (locations or {}).get(pid)
    found, why = bathhouse_of(conn, room)
    if not found:
        return {"ok": False, "reason": why}
    sid, keeper = found
    if _talk_live(conn):
        return {"ok": False, "reason": "You are in the middle of a talk; end it first."}
    st = fight.current(conn)
    if st and not st.get("ended"):
        return {"ok": False, "reason": "Not in the middle of a fight."}
    closed = _keeper_closed(conn, keeper, sid)
    if closed:
        return {"ok": False, "reason": closed}

    day = _now_abs(conn) // 1440
    if bathed_today(conn, pid, day):
        return {"ok": False, "reason": "You have bathed today; once is enough."}
    comp = company_of(conn, pid)
    if with_cids is None:
        # Not named (the wheel's "Take a bath"): every member of his company
        # standing in this hall with him, by id.
        with_cids = sorted(c for c in comp if (locations or {}).get(c) == room)
    wanted = []
    for c in with_cids or ():
        c = str(c or "").strip()
        if not c or c == pid or c in wanted:
            continue
        if c not in comp or (locations or {}).get(c) != room:
            return {"ok": False, "reason": "One you named is not of your company here."}
        wanted.append(c)
    bathers = [pid] + [c for c in wanted if not bathed_today(conn, c, day)]
    if purse.balance(conn, (purse.CHAR, pid)) < BATH_PENCE:
        return {"ok": False, "reason": f"A bath is {BATH_PENCE}d a head, and your purse is short."}
    # as many as his purse covers, the lord first
    bathers = bathers[:max(1, purse.balance(conn, (purse.CHAR, pid)) // BATH_PENCE)]
    paid = 0
    for c in list(bathers):
        moved = purse.transfer(conn, (purse.CHAR, pid), (purse.CHAR, keeper), BATH_PENCE,
                               "the bathhouse")
        if moved != BATH_PENCE:
            if c == pid:
                return {"ok": False, "reason": "The keeper could not take your coin."}
            bathers.remove(c)
            continue
        paid += moved
    # THE ORDER: the hour first, the bars after (they are lazy - a fill before the advance is
    # decayed by the hour it paid for).
    snap = world_clock.advance(conn, BATH_MINUTES, reason="bath", dispatch_idle=False,
                               lanes_timeout_s=world_clock.PUMP_WAIT["talk"])
    now_after = _now_abs(conn)
    named = []
    for c in bathers:
        needs.fill(conn, c, now_after, why="a bath", ease=BATH_EASE, energy=BATH_ENERGY)
        try:
            affect.feel(conn, c, stress=-BATH_STRESS, now_min=now_after, why="a bath", tag="bath")
        except Exception as exc:
            print(f"[bath] stress not eased for {c}: {exc}")
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": c})
        named.append({"cid": c, "name": (row[0] if row else "") or ""})
    _stamp_bathed(conn, bathers, day)
    return {"ok": True, "paid": paid, "bathers": named, "minutes": BATH_MINUTES,
            "keeper": keeper, "clock": snap}


# ---------------------------------------------------------------------------
# S4. the barber (bugs/triaged/20261120-220110-i-would-like-to-be-able-to-change-my-hai)
# ---------------------------------------------------------------------------
# Inside a town Barber-Surgeon's shop, with the barber himself in the building and awake, the lord
# has his hair cut to any SHORTER length for a fee to the barber's purse. Unlike the bath it may be
# done in a talk WITH the barber (the shop bar's "Have my hair cut"); then the minutes go on the
# clock by write_clock, as a parley's own act does (act_engine._finish), so no idle pass walks the
# barber out mid-cut. It grows back (physique.hair_regrow_pass).
BARBER_SUBCAT = "Barber-Surgeon"
BARBER_PENCE = 1
BARBER_MINUTES = 20
BARBER_ABED = "The barber is abed; the shop is shut for the night."


def barber_abed(conn, keeper):
    """BARBER_ABED at household night or while the barber himself sleeps (verb_law._asleep), else
    ''. trade_engine.room_shop reads it too, so the parley bar's tile disables (diff review N7)."""
    import world_clock
    from db import verb_law
    if world_clock.household_night_now(conn) or (keeper and verb_law._asleep(conn, keeper, _now_abs(conn))):
        return BARBER_ABED
    return ""


def barber_of(conn, pid, locations):
    """((structure id, keeper cid), '') when the lord stands inside a Barber-Surgeon's shop whose
    living barber is in it and open, else (None, reason)."""
    from db import trade_engine
    room = (locations or {}).get(pid)
    sid, blob, _lt, _n = _structure_of(conn, room)
    if not sid or blob.get("charter_subcategory") != BARBER_SUBCAT:
        return None, "There is no barber here."
    # Free (diff review N7/C12): a gaoled or outlawed barber cuts no one; nor one asleep, nor one
    # the map does not place in his own shop (an unplaced barber is not "here" - no `at is None` pass).
    master = trade_engine._master_of(conn, sid, BARBER_SUBCAT, free_on_day=_now_abs(conn) // 1440)
    if not master:
        return None, "The barber is not to be found."
    keeper = master["cid"]
    abed = barber_abed(conn, keeper)
    if abed:
        return None, abed
    at = (locations or {}).get(keeper)
    if not at or not trade_engine.lord_at_counter(conn, sid, at):
        return None, "The barber is out."
    shut = trade_engine._holy_shut(conn, {"subcat": BARBER_SUBCAT, "master": master,
                                          "structure_id": sid, "name": BARBER_SUBCAT})
    if shut:
        return None, shut
    return (sid, keeper), ""


def _talk_with(keeper):
    """(talk live, the keeper is in it) for the lord's own parley."""
    try:
        import mainref
        m = mainref.live_main()
        members = set(getattr(m, "active_parley_members", None) or ()) if m is not None else set()
    except Exception:
        members = set()
    return bool(members), keeper in members


def barber_view(conn, pid, locations):
    """The barber's window: {here, open, reason, length, length_words, locked, cuts: [{length,
    words}], price, purse}."""
    from db import dressing
    found, why = barber_of(conn, pid, locations)
    if found is None and why == "There is no barber here.":
        return {"here": False, "reason": why}
    o = dressing.hair_options(conn, pid) or {}
    scale = ("shorn", "cropped", "collar", "shoulder", "long", "waist")
    cur = o.get("length") or ""
    cuts = [{"length": s, "words": dressing.HAIR_LENGTH_WORDS[s]}
            for s in scale[:scale.index(cur)]] if cur in scale else []
    return {"here": True, "open": found is not None, "reason": why, "length": cur,
            "length_words": dressing.HAIR_LENGTH_WORDS.get(cur, cur),
            "locked": dressing.HAIR_LOCKED_WORDS.get(o.get("locked")) if o.get("locked") else None,
            "cuts": [] if o.get("locked") else cuts, "price": BARBER_PENCE,
            "purse": purse.balance(conn, (purse.CHAR, pid))}


def cut_hair(conn, pid, locations, length):
    """The cut: to `length`, shorter than his hair now. -> {ok: False, reason} (nothing spent) or
    {ok: True, paid, length, minutes, keeper, clock}."""
    import world_clock
    from db import dressing, fight, physique
    found, why = barber_of(conn, pid, locations)
    if not found:
        return {"ok": False, "reason": why}
    sid, keeper = found
    live, with_him = _talk_with(keeper)
    if (live or _talk_live(conn)) and not with_him:
        return {"ok": False, "reason": "You are in the middle of a talk; end it first."}
    st = fight.current(conn)
    if st and not st.get("ended"):
        return {"ok": False, "reason": "Not in the middle of a fight."}
    o = dressing.hair_options(conn, pid)
    if o is None:
        return {"ok": False, "reason": "The barber cannot cut your hair just now."}
    if o["locked"]:
        return {"ok": False, "reason": dressing.HAIR_LOCKED_WORDS.get(o["locked"], "")}
    scale = physique.ORDINAL_SCALES["hair_length"]
    cur = o["length"]
    if length not in scale or cur not in scale or scale.index(length) >= scale.index(cur):
        return {"ok": False, "reason": "A barber cuts hair shorter; he cannot make it grow."}
    keep = set((dressing.hair_options(conn, pid, plen=length) or {}).get("styles") or ())
    if purse.balance(conn, (purse.CHAR, pid)) < BARBER_PENCE \
            or purse.transfer(conn, (purse.CHAR, pid), (purse.CHAR, keeper), BARBER_PENCE,
                              "the barber") != BARBER_PENCE:
        return {"ok": False, "reason": f"A cut is {BARBER_PENCE}d, and your purse is short."}
    today = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    month = physique.hair_month(today[0].toordinal() if today and today[0] is not None else 1)

    def _cut(p):
        p.setdefault("hair_natural", cur)          # the FIRST cut's length: a second never forgets it
        p["hair_length"] = length
        p["hair_grow_month"] = month               # it grows from this cut
        if p.get("hair_style") not in keep:
            p.pop("hair_style", None)              # his own way at the new length (always valid)
    dressing.write_hair(conn, pid, _cut)
    if with_him:
        world_clock.write_clock(conn, BARBER_MINUTES)
        snap = {}
    else:
        snap = world_clock.advance(conn, BARBER_MINUTES, reason="barber", dispatch_idle=False,
                                   lanes_timeout_s=world_clock.PUMP_WAIT["talk"])
    return {"ok": True, "paid": BARBER_PENCE, "length": length, "minutes": BARBER_MINUTES,
            "keeper": keeper, "clock": snap or {}}


def _talk_live(conn):
    """A talk is live: the lord's parley set is not empty, or the game is in parley mode."""
    try:
        import parley_session
        if parley_session.player_parley_busy():
            return True
    except Exception:
        pass
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.current_mode, '')")
    return bool(row and row[0] == "parley")


# ---------------------------------------------------------------------------
# S3. alms seen
# ---------------------------------------------------------------------------

def alms_place(conn, loc_id):
    """The holy place the lord stands in or at the door of, as (node id, name), or None. A
    Structure whose blob names a Church, Chapel, Cathedral, Monastery, Shrine or Poorhouse (the
    structure node is the door; its rooms are within), or a castle Room whose role or name is
    Chapel. A street is not a holy place."""
    if not loc_id:
        return None
    sid, blob, ltype, name = _structure_of(conn, loc_id)
    if sid and (blob.get("charter_subcategory") in ALMS_HOLY_SUBCATS
                or blob.get("kind") in ALMS_HOLY_SUBCATS):
        return loc_id, name
    if ltype == "Room":
        from db import sneak_state
        rname, role = sneak_state._room_facts(conn, loc_id)
        if str(role or "").lower() == "chapel" or str(rname or "").strip().lower() == "chapel":
            return loc_id, rname or name
    return None


def alms_severity(pence):
    return 3 if pence >= ALMS_SEV_POUND else 2 if pence >= ALMS_SEV_CROWN else 1


def alms_witnesses(conn, pid, loc_id, locations, now_min):
    """The WRITTEN souls standing where the lord stands, awake: from `character_locations` through
    `eyeshot.who_sees`. Thin placeholder townsfolk never hold a deed (they carry no values and
    `word_spread` ignores them), so they are left out."""
    from db import eyeshot
    out = []
    for w in eyeshot.who_sees(conn, loc_id, pid, locations, now_min, include_player=False):
        if not w.get("is_placeholder") and w["cid"] != pid:
            out.append(w["cid"])
    return out


def record_alms_deed(conn, pid, pence_today, loc_id, locations, now_min, state):
    """Once a day, when the day's alms reach ALMS_DEED_FLOOR: the public `alms` deed, the lord as
    actor, the souls of the room as witnesses. `state` is religion_mechanics' state dict (the
    caller saves it): `state["alms_deed"] = {"day", "id", "sev"}`. A later gift the same day that
    lifts the day's sum to a higher band raises that deed's severity, and whoever stands where
    he gives it THEN is taught the deed too. Witnesses are taught only after the severity is
    set (react() reads it). Returns the deed id or None."""
    from db import deeds
    day = int(now_min) // 1440
    if int(pence_today) < ALMS_DEED_FLOOR:
        return None
    sev = alms_severity(int(pence_today))
    have = state.get("alms_deed") or {}
    # Who stands there NOW saw THIS gift (a second gift in another place the same day has its own
    # room of witnesses; review B4).
    witnesses = alms_witnesses(conn, pid, loc_id, locations, now_min)
    if int(have.get("day") or 0) == day and have.get("id"):
        if sev > int(have.get("sev") or 0):
            conn.execute("MATCH (d:Deed {id: $d}) SET d.severity = $s", {"d": have["id"], "s": sev})
            state["alms_deed"] = {"day": day, "id": have["id"], "sev": sev}
        for w in witnesses:                      # severity first: react() reads it
            deeds.learn(conn, w, have["id"], "saw", int(now_min))
        return None
    # The deed is made with NO witnesses, its severity set, and only then are they taught:
    # record() teaches them at once, and react() would read the catalogue's default salience (4)
    # before the gift's own band was written (review B4).
    did = deeds.record(conn, "alms", pid, place_id=loc_id or "", minute=int(now_min),
                       crime_key="", origin="play", deed_id=f"deed_alms_{pid}_{day}",
                       witnesses=())
    if did:
        conn.execute("MATCH (d:Deed {id: $d}) SET d.severity = $s", {"d": did, "s": sev})
        state["alms_deed"] = {"day": day, "id": did, "sev": sev}
        for w in witnesses:
            deeds.learn(conn, w, did, "saw", int(now_min))
    return did
