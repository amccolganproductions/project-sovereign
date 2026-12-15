"""Road events — the road bites back, rarely and fairly (travel epic M3).

Deterministic per-leg rolls in the house crc32 style: everything is
recomputable from the journey row alone, so a restart never re-rolls a fate.
One rolled event per day-leg at most, plus deterministic set-pieces where the
road crosses a tollgate or a watched realm border. Outcomes wound, rob, or
delay — and, rarely, kill: a wounded NPC guard or companion may not see the
far gate (ROAD_DEATH_P, death epic M3). Leaders and the player's party are
exempt; their wounds still close.

Pure logic where possible; resolve() takes the live conn for gold/wounds.
"""
import zlib

from db import finance_model
from db import purse
from db import tolls

EVENT_BASE_P = 18
ROAD_MOD = {"offroad": 12, "local": 6, "mountain": 8, "mixed": 4, "kings": 0}
PREP_GUARDS_SAFE = 8            # a wall of spears discourages ambition
TYPE_WEIGHTS = [
    ("bandits", 22), ("trader", 20), ("weather", 24),
    ("lame_horse", 12), ("omen", 22),
]
BANDIT_FLAVOR_STRENGTH = 12     # bands melt into the trees past this
# All coin below is SILVER PENCE (finance epic M0).
TOLL_GOLD_PER_HEAD = tolls.KIND_BASE["pass"]   # 2d a head at a pass gate; every rate lives in db/tolls.py
BORDER_ESCORT_GOLD = 36         # 3s buys a bored spearman's first mile
PAYOFF_BASE, PAYOFF_PER_RANK = 60, 30   # bandit bands and closed borders

# What a bandit ambush does to the riders' inner state (2026-09-22; tune here).
# Stress moves every rider still alive through affect.feel (persists, decays
# nightly, capped at +/-35 net per soul per day); ease and purpose move through
# needs.fill (a no-op for a soul whose bars are not live). Deterred moves nothing.
BANDIT_PAID_LEADER_EASE = -8            # paid off: swallowed pride
BANDIT_WON_STRESS = 6                   # stood and won: steel was drawn
BANDIT_WON_LEADER_PURPOSE = 10
BANDIT_FELLED_OUTLAW_PURPOSE = 10       # ...and the named wolf's-head fell
BANDIT_LOST_STRESS = 12                 # stood and lost
BANDIT_LOST_EASE = -16
BANDIT_SPURRED_STRESS = 4               # spurred through clean
BANDIT_SPURRED_HURT_STRESS = 8          # spurred through, someone hurt
BANDIT_SPURRED_HURT_LEADER_EASE = -8
BANDIT_WOUNDED_STRESS = 12              # MORE, on each wounded soul (lost/spurred)


def _crc(s):
    return zlib.crc32(s.encode("utf-8")) & 0xFFFFFFFF


def _gold_of(conn, cid):
    return purse.balance(conn, ("char", cid))


def _spend(conn, cid, amount):
    # Coin leaves the world (to=None); a short purse pays what it has and
    # never goes below 0 -- the clamp this helper always carried.
    purse.pay(conn, cid, int(amount), why="spent on the road", partial=True)


def _is_escorted_train(j):
    if not isinstance(j, dict):
        return False
    if j.get("kind") not in ("merchant_run", "merchant_return"):
        return False
    cargo = j.get("cargo") or {}
    if float(cargo.get("escort") or 0.0) > 0.0:
        return True
    if cargo.get("escort_cids") or (j.get("party") or {}).get("knights"):
        return True
    return False


def strength_of(conn, j):
    """Guards + riding knights' lance_strength + 2×knightly companions + title
    tier — how hard the party looks."""
    party = j.get("party") or {}
    # Knights riding in their own row (knights epic P3; Knights II K3/K4) bring
    # their lance (squire + men-at-arms) and weigh lance_strength each.
    kn_cids = [str(c) for c in (party.get("knights") or []) if c]
    if j.get("kind") == "knight_patrol":
        leader_cid = str(party.get("leader") or j.get("char_id") or "")
        if leader_cid and leader_cid not in kn_cids:
            kn_cids.append(leader_cid)
    kn_w = 0.0
    if kn_cids:
        if conn is not None:
            try:
                from db import knights as _kn
                lmap = _kn.lance_strength_many(conn, kn_cids)
                kn_w = sum(
                    (float(lmap[c]) if float(lmap.get(c) or 0.0) > 0.0 else 2.0)
                    for c in kn_cids
                )
            except Exception:
                kn_w = 2.0 * len(kn_cids)
        else:
            kn_w = 2.0 * len(kn_cids)
    elif _is_escorted_train(j):
        try:
            from db import merchant_travel as _mt, manpower as _mp
            kn_w = float(_mt.escort_weight_of(conn, j)) * float(_mp.LANCE_REF)
        except Exception:
            kn_w = float((j.get("cargo") or {}).get("escort") or 0.0) * 7.0
    s = len(party.get("guards") or []) + kn_w + int(j.get("tier", 1))
    comps = list(party.get("companions") or [])
    if comps and conn is not None:
        try:
            res = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids RETURN c.roles",
                {"ids": comps})
            while res.has_next():
                roles = [str(x).lower() for x in (res.get_next()[0] or [])]
                if any("knight" in r for r in roles):
                    s += 2
        except Exception:
            pass
    return s


def _party_size(j):
    from db.journey_runtime import party_cids
    return len(party_cids(j))


def _toll_kind_of(toll):
    """'pass' | 'bridge' | 'road' for an itinerary toll row; a row written
    before toll houses (a name and a minute) is the pass gate it was."""
    return toll.get("kind") or tolls.toll_kind(toll.get("name")) or "pass"


# PLACEHOLDER: a real toll-house fight replaces this. A quarrel at the bar
# (the keeper parley's "fight") costs the leader the county lord's good
# opinion, whether he pays double or turns back.
TOLL_QUARREL_OPINION = -10


def _toll_quarrel(conn, toll, leader):
    """The county lord hears of the quarrel: his OPINION_OF the leader drops
    by TOLL_QUARREL_OPINION. Never raises into resolve()."""
    if conn is None or not leader:
        return
    try:
        lord, _name = tolls.county_lord(conn, (toll or {}).get("county"))
        if lord and lord != leader:
            from db import drama_engine as _de
            _de._bump_edge(conn, lord, leader, "OPINION_OF", TOLL_QUARREL_OPINION)
    except Exception as e:
        print(f"[travel] toll quarrel opinion skipped: {e}")


# ---------------------------------------------------------------------------
# What waits on a leg — pure, deterministic, replayable.
# ---------------------------------------------------------------------------

def rolled_event(j, leg):
    """The (at most one) chance event on this day-leg, or None."""
    if (j and j.get("by_sea")) or (leg and leg.get("road") == "sea"):
        return None
    trip, n = j.get("trip_id", ""), leg["leg"]
    p = EVENT_BASE_P + ROAD_MOD.get(leg.get("road", "kings"), 0)
    party = j.get("party") or {}
    if len(party.get("guards") or []) >= PREP_GUARDS_SAFE:
        p -= 4
    if int(j.get("provisions", 0)) <= 0:
        p += 8
    if _crc(f"{trip}|{n}|roll") % 100 >= max(2, p):
        return None
    # Lawless counties tilt the mix toward bandits: leg banditry 0-100 is
    # baked by build_itinerary from the county blobs the leg rides through
    # (None on pre-banditry worlds -> the old neutral odds). Weights are
    # DATA, not dice — the crc roll stays deterministic and replayable.
    b = leg.get("banditry")
    b = 30 if b is None else max(0, min(100, int(b)))
    weights = [(name, (max(4, int(w * (0.3 + b / 40.0))) if name == "bandits" else w))
               for name, w in TYPE_WEIGHTS]
    total = sum(w for _, w in weights)
    pick = _crc(f"{trip}|{n}|type") % total
    etype = weights[-1][0]
    for name, w in weights:
        pick -= w
        if pick < 0:
            etype = name
            break
    span = leg["m1"] - leg["m0"]
    when = leg["m0"] + span * (0.25 + (_crc(f"{trip}|{n}|when") % 50) / 100.0)
    return {"etype": etype, "minute": round(when, 1),
            "key": f"{trip}_{n}_{etype}", "leg": n}


def leg_interruptions(j, leg):
    """Everything pause-worthy on this leg, minute-ordered, unresolved:
    the rolled event, watched border crossings, tollgates."""
    if (j and j.get("by_sea")) or (leg and leg.get("road") == "sea"):
        return []
    out = []
    resolved = set(j.get("resolved") or [])
    ev = rolled_event(j, leg)
    if ev:
        out.append(ev)
    trip = j.get("trip_id", "")
    for i, b in enumerate(j.get("borders") or []):
        if leg["m0"] < b["minute"] <= leg["m1"] and b.get("stance") in ("wary", "closed"):
            out.append({"etype": "border", "minute": b["minute"],
                        "key": f"{trip}_border_{i}", "leg": leg["leg"], "data": b})
    for i, tg in enumerate(j.get("tolls") or []):
        # EVERYONE PAYS (phase 4b: no king's exemption) — except in his own
        # lands: a toll whose county he or a title above it holds is `own`
        # (tolls.mark_own) and never halts him (flavor_crossings says so in
        # passing).
        if tg.get("own"):
            continue
        if leg["m0"] < tg["minute"] <= leg["m1"]:
            out.append({"etype": "tollgate", "minute": tg["minute"],
                        "key": f"{trip}_toll_{i}", "leg": leg["leg"], "data": tg})
    out = [e for e in out if e["key"] not in resolved]
    out.sort(key=lambda e: e["minute"])
    return out


def next_interruption(j, leg):
    """The first unresolved interruption still ahead of the party."""
    done = float(j.get("minutes_done", 0))
    for e in leg_interruptions(j, leg):
        if e["minute"] > done + 0.25:
            return e
    return None


def flavor_crossings(j, m0, m1):
    """Open borders (and the player's own toll houses) passed in (m0, m1]:
    no pause, one waved-through line each. Returns [(key, line)] — the
    caller marks keys resolved."""
    if j and j.get("by_sea"):
        return []
    out = []
    trip = j.get("trip_id", "")
    resolved = set(j.get("resolved") or [])
    for i, b in enumerate(j.get("borders") or []):
        key = f"{trip}_border_{i}"
        if key in resolved or b.get("stance") != "open":
            continue
        if m0 < b["minute"] <= m1:
            name = b.get("to_name") or "the next realm"
            out.append((key, f"The border guards of {name} wave the party through."))
    # The player's own toll houses: his keeper lifts the bar unasked. (An
    # NPC's own house needs no line; it never halted him either.)
    if j.get("is_player"):
        for i, tg in enumerate(j.get("tolls") or []):
            key = f"{trip}_toll_{i}"
            if not tg.get("own") or key in resolved:
                continue
            if m0 < tg["minute"] <= m1:
                out.append((key, f"Passed my own toll house at {tg.get('name') or 'the toll house'}."))
    return out


# ---------------------------------------------------------------------------
# The event as the player meets it: title, narration, stakes, chips.
# ---------------------------------------------------------------------------

def _band_size(ev):
    return 3 + _crc(f"{ev['key']}|band") % 6


def _party_carried_lots(conn, j):
    """Carried lot ItemNodes on the player's party leader, sorted by item id."""
    if conn is None or not isinstance(j, dict):
        return []
    if j.get("kind") in (
            "npc_visit", "npc_return", "merchant_run", "merchant_return",
            "pilgrimage_run", "pilgrimage_return", "kin_visit_run", "kin_visit_return"):
        return []
    leader = (j.get("party") or {}).get("leader") or j.get("char_id")
    if not leader:
        return []
    try:
        from db import trade_engine as _te
        return _te.carried_lots(conn, leader)
    except Exception:
        return []


def _bandit_county(conn, j, ev):
    ev = ev or {}
    if ev.get("county"):
        return ev["county"]
    _itin = j.get("itinerary") or []
    _leg = next((l for l in _itin if l.get("leg") == ev.get("leg")), None)
    if _leg is None and _itin:
        try:
            from db.journey_runtime import _leg_at
            _leg = _leg_at(j)
        except Exception:
            _leg = _itin[0]
    _cid = (_leg or {}).get("county")
    if not _cid and j.get("leg_counties"):
        _idx = int(ev.get("leg", 1) or 1) - 1
        _pl = j["leg_counties"]
        if 0 <= _idx < len(_pl) and _pl[_idx]:
            _cid = _pl[_idx][0] if isinstance(_pl[_idx], (list, tuple)) else _pl[_idx]
    if not _cid and _leg and _leg.get("edges") and conn is not None:
        _edges = _leg.get("edges") or []
        _nid = _edges[0][0] if _edges and _edges[0] else None
        if _nid:
            from db import deeds as _deeds
            _cid = _deeds.county_of_place(conn, _nid)
    if not _cid and j.get("from") and conn is not None:
        from db import deeds as _deeds
        _cid = _deeds.county_of_place(conn, j["from"])
    if not _cid and j.get("to") and conn is not None:
        from db import deeds as _deeds
        _cid = _deeds.county_of_place(conn, j["to"])
    return _cid


def _note_lot_robbery(conn, j, ev):
    if conn is None:
        return
    try:
        from db import finance_engine as _fe
        from db import finance_roads as _fr
        from db import trade_engine as _te
        _cid = _bandit_county(conn, j, ev)
        if _cid:
            _st = _fe._load_state(conn)
            _day_ord = int(j.get("depart_day") or _te._today(conn).toordinal())
            _fr.note_robbery(_st, _cid, _day_ord)
            _fe._save_state(conn, _st)
    except Exception as _re:
        print(f"[travel] lot robbery note skipped: {_re}")


def describe(conn, j, ev):
    etype = ev["etype"]
    tier = int(j.get("tier", 1))
    size = _party_size(j)
    s = strength_of(conn, j)
    leader = (j.get("party") or {}).get("leader") or j["char_id"]
    gold = _gold_of(conn, leader) if conn is not None else 0
    mode = j.get("mode", "foot")

    if etype == "bandits":
        band = _band_size(ev)
        if s >= BANDIT_FLAVOR_STRENGTH:
            return {"key": ev["key"], "etype": etype,
                    "title": "Shapes in the treeline",
                    "narration": (f"Rough men count your {size} riders and the steel among them "
                                  "— and melt back into the trees. Numbers have their own eloquence."),
                    "stakes": None,
                    "choices": [{"id": "ride_on", "label": "Ride on"}]}
        # The wolf's head on the road (justice M5): a county's outlaws are
        # NAMED souls now — the same keyed pick dresses the same ambush.
        leader_line = ""
        try:
            from db import justice_engine as _je
            _ocid, _oname = _je.pick_outlaw(conn, ev["key"])
            if _oname:
                leader_line = (f" At their head, a face the shire knows: "
                               f"{_oname}, made wolf's-head at the moot.")
        except Exception:
            leader_line = ""
        lots = _party_carried_lots(conn, j)
        total_lots = sum(int(x.get("n") or 0) for x in lots)
        if total_lots > 0:
            import math
            take_n = max(1, math.ceil(total_lots / 3))
            choices = [
                {"id": "stand", "label": "Stand firm", "note": "⚠ steel may be drawn"},
                {"id": "pay",
                 "label": f"Yield a third of the load ({take_n} of {total_lots} {'lot' if total_lots == 1 else 'lots'})",
                 "note": None},
            ]
        else:
            choices = [
                {"id": "stand", "label": "Stand firm", "note": "⚠ steel may be drawn"},
                {"id": "pay", "label": f"Pay them off ({finance_model.fmt_lsd(PAYOFF_BASE + PAYOFF_PER_RANK * band)})",
                 "note": None if gold >= PAYOFF_BASE + PAYOFF_PER_RANK * band else "your purse is light"},
                {"id": "ride", "label": "Spur through them",
                 "note": "⚠ a gamble" + ("" if mode != "foot" else " — and you are afoot")},
            ]
        return {"key": ev["key"], "etype": etype,
                "title": "Bandits on the road",
                "narration": (f"{band} armed men step from the brush ahead, blades loose. "
                              f"Their leader names a price for the road.{leader_line}"),
                "stakes": f"Your strength: {s}. Theirs: a band of {band}.",
                "choices": choices}
    if etype == "trader":
        return {"key": ev["key"], "etype": etype,
                "title": "A trader on the road",
                "narration": ("A wagon jingles toward you under a patched canvas — a trader "
                              "making the same road the other way, glad of honest company."),
                "stakes": None,
                "choices": [
                    {"id": "buy", "label": "Buy provisions (1d a person-day)",
                     "note": f"purse: {finance_model.fmt_lsd(gold)}"},
                    {"id": "news", "label": "Trade news of the road"},
                    {"id": "pass", "label": "Pass with a nod"},
                ]}
    if etype == "weather":
        return {"key": ev["key"], "etype": etype,
                "title": "The sky turns",
                "narration": ("The wind swings and the rain arrives sideways. The road "
                              "softens to mire under hoof and wheel."),
                "stakes": None,
                "choices": [
                    {"id": "push", "label": "Push through it", "note": "slow going"},
                    {"id": "shelter", "label": "Shelter until it passes", "note": "lose the afternoon"},
                ]}
    if etype == "lame_horse":
        horse = j.get("horse") if isinstance(j.get("horse"), dict) else None
        h_name = (horse.get("given_name") or horse.get("name") or "").strip() if horse else ""
        thing = ("A carriage wheel cracks on a stone" if mode == "carriage"
                 else (f"{h_name} pulls up lame" if h_name else "One of the horses pulls up lame") if mode == "horse"
                 else "A companion's boot gives out on the stones")
        return {"key": ev["key"], "etype": etype,
                "title": "Trouble in the column",
                "narration": f"{thing}. The column bunches and halts.",
                "stakes": None,
                "choices": [
                    {"id": "rest", "label": "See to it properly", "note": "two hours lost"},
                    {"id": "press", "label": "Press on regardless", "note": "⚠ it may worsen"},
                ]}
    if etype == "omen":
        return {"key": ev["key"], "etype": etype,
                "title": "An omen by the road",
                "narration": ("A gallows-tree stands at the crossroads, its rope long rotted. "
                              "Crows watch the party pass in silence."),
                "stakes": None,
                "choices": [
                    {"id": "sign", "label": "Make the sign against evil"},
                    {"id": "ride_past", "label": "Ride past without a word"},
                ]}
    if etype == "tollgate":
        # One parley per toll (phase 4b): before it the keeper can be spoken
        # with; after it the flag on the event (tolls.next_outcome) decides
        # what is left to do. Everyone pays — rank buys nothing at the bar.
        toll = ev.get("data") or {}
        name = toll.get("name", "A tollgate")
        kind = _toll_kind_of(toll)
        rate = tolls.per_head(toll)
        cost = rate * size
        state = ev.get("toll_outcome")
        outcome = (state or {}).get("outcome")
        fmt = finance_model.fmt_lsd
        wait = {"id": "wait", "label": "Wait for the change of watch",
                "note": "four hours lost"}
        words = tolls.rate_words(rate)
        if kind == "ferry":
            narration = ("The ferry lies at the landing, its rope sagging across the water. "
                         f"The ferryman holds out a hand for the fare: {words} a head, {size} heads.")
        elif kind == "bridge":
            narration = ("A chain hangs across the bridge-end from the toll house door. "
                         f"The keeper does not trouble to stand: {words} a head, {size} heads.")
        elif kind == "road":
            narration = ("Where the King's Road crosses the march, a toll house keeps a "
                         "barrier across the way. A clerk with a tally stick counts heads: "
                         f"{words} a head, {size} heads.")
        else:
            narration = ("A bar of iron-bound oak drops across the pass road. "
                         f"The keeper leans out: {words} a head, {size} heads.")
        if outcome in ("free", "bribed", "paid"):
            choices = [{"id": "ride_through", "label": "Ride through"}]
        elif outcome == "fight":
            # PLACEHOLDER: a real toll-house fight replaces this.
            narration = ("The keeper bawls for the guard. Staves come down across the "
                         "road and a horn sounds from the toll house. There is no passing "
                         "now without coin, and more of it.")
            choices = [{"id": "pay_double", "label": f"Pay double ({fmt(2 * cost)})",
                        "note": None if gold >= 2 * cost else "your purse is light"},
                       {"id": "turn_back", "label": "Turn back (six hours lost)"}]
        elif outcome == "haggled":
            agreed = tolls.owed(state, size)
            choices = [{"id": "pay", "label": f"Pay the agreed toll ({fmt(agreed)})",
                        "note": None if gold >= agreed else "your purse is light"},
                       wait]
        else:
            choices = [{"id": "pay",
                        "label": f"Pay the toll ({fmt(rate)} × {size} = {fmt(cost)})",
                        "note": None if gold >= cost else "your purse is light"}]
            if state is None and j.get("is_player") and toll.get("id"):
                # The keeper himself, when he already stands in the house;
                # the column's seating (travel_api.travel_column) makes one
                # when it stands empty and answers with him.
                keeper = None
                k = tolls.keeper_of(conn, toll["id"])
                if k:
                    shown = k[1]
                    try:
                        from db.name_knowledge import perceived_npc
                        shown = perceived_npc(conn, leader, k[0], k[1], roles=k[2])["name"]
                    except Exception:
                        pass
                    keeper = {"id": k[0], "name": shown}
                choices.append({"id": "speak", "label": "Speak with the keeper",
                                "keeper": keeper})
            choices.append(wait)
        return {"key": ev["key"], "etype": etype,
                "title": name,
                "narration": narration,
                "stakes": None, "choices": choices}
    if etype == "border":
        b = ev.get("data") or {}
        realm = b.get("to_name") or "the next realm"
        if b.get("stance") == "closed":
            cost = PAYOFF_BASE + PAYOFF_PER_RANK * tier
            return {"key": ev["key"], "etype": etype,
                    "title": f"The border into {realm} is closed",
                    "narration": (f"Spears cross before the marker stone. {realm} admits no "
                                  "travellers — the guards will not say why."),
                    "stakes": "The border is closed. This is no misunderstanding.",
                    "choices": [
                        {"id": "bribe", "label": f"Weight their palms ({finance_model.fmt_lsd(cost)})",
                         "note": "⚠ they may take it and still refuse"},
                        {"id": "wait_papers", "label": "Camp at the marker and wait for leave",
                         "note": "half a day lost"},
                    ]}
        return {"key": ev["key"], "etype": etype,
                "title": f"Questions at the {realm} border",
                "narration": (f"The border watch of {realm} steps into the road. Not hostile — "
                              "but not moving, either. Who are you, and what is your business?"),
                "stakes": None,
                "choices": [
                    {"id": "state_business", "label": "State your name and business",
                     "note": "your rank may carry it"},
                    {"id": "escort", "label": f"Pay for an escort ({finance_model.fmt_lsd(BORDER_ESCORT_GOLD)})"},
                    {"id": "wait", "label": "Wait until the watch loses interest",
                     "note": "two hours lost"},
                ]}
    if etype == "crossing":
        return _crossing(conn, j, ev)
    return {"key": ev["key"], "etype": etype, "title": "Something on the road",
            "narration": "The outriders signal a halt — then wave it off.",
            "stakes": None, "choices": [{"id": "ride_on", "label": "Ride on"}]}


def _patrol_road_news(conn, j, ev):
    """Word of the roads a patrolling knight rode: the county's banditry (in
    words, never raw numbers) and any bandit fight he had on this circuit."""
    d = (ev or {}).get("data") or {}
    county_id = str(d.get("county_id") or "")
    if not county_id and isinstance(j, dict):
        county_id = str(_bandit_county(conn, j, ev) or "")
    county_name = "the shire"
    banditry_val = 30
    if conn is not None and county_id:
        try:
            res = conn.execute(
                "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                {"id": county_id},
            )
            if res.has_next():
                nm = res.get_next()[0]
                if nm:
                    county_name = str(nm)
        except Exception:
            pass
        # finance_roads.banditry_of reads the county's own blob (one store).
        banditry_val = -1
        try:
            import json as _json
            from db import finance_roads as _fr
            res = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.blob",
                               {"id": county_id})
            if res.has_next():
                raw = res.get_next()[0]
                banditry_val = int(_fr.banditry_of(_json.loads(raw) if raw else {}))
        except Exception:
            banditry_val = -1

    if banditry_val < 0:
        road_words = f"there is little to tell of the roads of {county_name}"
    elif banditry_val <= 15:
        road_words = f"the roads of {county_name} are quiet and well-kept"
    elif banditry_val <= 35:
        road_words = f"the roads of {county_name} see only petty footpads"
    elif banditry_val <= 60:
        road_words = f"bold outlaws watch the roads of {county_name} from the brush"
    else:
        road_words = f"the roads of {county_name} are thick with outlaws and unsafe for unguarded carts"

    wps = [str(w) for w in (d.get("waypoint_names") or []) if w]
    # NARRATION of the patrol's report - never a canned spoken line (user rule:
    # a soul's own words are always model-written) - and no pronoun (a knight
    # may be a Dame).
    via_clause = (f"The patrol rode by {', '.join(wps[:3])}; by its report, {road_words}."
                  if wps else f"The patrol rode the county circuit; by its report, {road_words}.")

    fights = list(d.get("bandit_fights") or [])
    if not fights and conn is not None and d.get("char_id"):
        try:
            from db import knights as _kn
            pj = _kn.patrol_out_map(conn).get(str(d["char_id"]))
            if pj:
                fights = list(pj.get("bandit_fights") or [])
        except Exception:
            pass

    if fights:
        last = fights[-1] if isinstance(fights[-1], dict) else {}
        if last.get("outcome") == "lost":
            fight_clause = "It met a strong band of outlaws on the road and took losses in the fight."
        else:
            fight_clause = "It fought a band of outlaws on the road and drove them into the brush."
    else:
        fight_clause = "No outlaws tried the lance on this round."
    return f"{via_clause} {fight_clause}"


def _crossing(conn=None, j=None, ev=None, choice=None):
    """Crossing card (`choice is None`) and resolution (`choice is not None`)
    for meeting an NPC train, war host, or `knight_patrol` on the road."""
    # Allow flexible call shapes: _crossing(ev), _crossing(j, ev), _crossing(conn, j, ev[, choice])
    if ev is None:
        if isinstance(conn, dict) and ("etype" in conn or "data" in conn):
            ev, conn, j = conn, None, {}
        elif isinstance(j, dict) and ("etype" in j or "data" in j):
            ev = j
            if isinstance(conn, dict):
                j, conn = conn, None
            else:
                j = {}
        elif isinstance(conn, dict) and isinstance( conn.get("pending_event"), dict):
            j, ev, conn = conn, conn["pending_event"], None
    ev = ev or (j.get("pending_event") if isinstance(j, dict) else None) or {}
    d = ev.get("data") or {}
    kind = str(d.get("kind") or "")
    who = d.get("name", "A household knight" if kind == "knight_patrol" else "A noble")
    who_mid = d.get("name_mid") or who

    if choice is None:
        if kind == "npc_war_host":
            return {
                "key": ev.get("key", "crossing"),
                "etype": "crossing",
                "title": "An army on the road",
                "narration": (
                    f"{who} comes up the road in column — spears "
                    f"past counting, wagons behind, bound for "
                    f"{d.get('heading', 'the war')}. The sergeants "
                    "wave your party onto the verge and the "
                    "column takes an hour to pass."
                ),
                "stakes": None,
                "choices": [
                    {"id": "exchange_news", "label": "Ask the rearguard for news"},
                    {"id": "press_on", "label": "Keep to the verge and ride on"},
                ],
            }
        if kind == "knight_patrol":
            wps = [str(w) for w in (d.get("waypoint_names") or []) if w]
            circuit_str = (
                f"riding the circuit through {', '.join(wps[:3])}"
                if wps else "riding the county circuit"
            )
            return {
                "key": ev.get("key", "crossing"),
                "etype": "crossing",
                "title": f"{who} on patrol",
                "narration": (
                    f"{who} reins in at the head of the lance — {circuit_str}. "
                    "The riders lift their lances in salute as your column approaches."
                ),
                "stakes": None,
                "choices": [
                    {"id": "exchange_news", "label": "Exchange news"},
                    {"id": "press_on", "label": "Press on"},
                ],
            }
        return {
            "key": ev.get("key", "crossing"),
            "etype": "crossing",
            "title": f"{who} on the road",
            "narration": (
                f"{who}'s train comes on at a walk — {d.get('party_size', 3)} riders "
                f"under colors, bound for {d.get('heading', 'somewhere ahead')}. "
                "Outriders exchange wary nods."
            ),
            "stakes": None,
            "choices": [
                {"id": "exchange_news", "label": "Exchange news of the roads"},
                {"id": "press_on", "label": "A nod in passing"},
            ],
        }

    norm_choice = str(choice).strip().lower().replace(" ", "_")
    effects = []
    if norm_choice == "exchange_news":
        if kind == "knight_patrol":
            line = _patrol_road_news(conn, j, ev)
            effects.append("News exchanged on the road.")
            narration = (
                f"{who} draws rein beside your stirrup and gives word of the patrol: "
                f'"{line}"'
            )
            journal = f"Met {who_mid} on patrol and heard word of the county roads."
        else:
            line = _destination_news(conn, j or {})
            effects.append("News exchanged on the road.")
            narration = (
                f"The columns halt stirrup to stirrup a while. {who} "
                f'shares what they know: "{line}"'
            )
            journal = f"Crossed paths with {who_mid} on the road; we traded news."
    else:
        if kind == "knight_patrol":
            narration = f"{who} dips the pennon in salute and leads the lance on along the county road."
            journal = f"Passed {who_mid} riding patrol on the county road."
        else:
            narration = "The trains pass at a walk, colors dipped in courtesy."
            journal = f"Passed {who_mid}'s train on the road."
    return {"narration": narration, "effects": effects, "journal": journal}


# ---------------------------------------------------------------------------
# Resolution — applies gold/provisions/wounds/delay, journals, rides on.
# ---------------------------------------------------------------------------

def auto_policy(ev, j=None):
    """What a sensible steward decides when nobody is watching.
    K4: `knight_patrol` circuits and escorted merchant trains STAND against
    bandits (never pay)."""
    etype = (ev or {}).get("etype")
    if etype == "bandits" and isinstance(j, dict):
        if j.get("kind") == "knight_patrol" or _is_escorted_train(j):
            return "stand"
    return {
        "bandits": "pay", "trader": "pass", "weather": "push",
        "lame_horse": "rest", "omen": "ride_past",
        "tollgate": "pay", "border": "wait", "crossing": "press_on",
    }.get(etype, "ride_on")


def _wound(j, count):
    """Pick who takes hurt: guards first, never the leader while others stand."""
    party = j.setdefault("party", {})
    pool = list(party.get("guards") or []) + list(party.get("companions") or [])
    if not pool:
        pool = [party.get("leader") or j["char_id"]]
    wounded = list(party.get("wounded") or [])
    picks = sorted(pool, key=lambda c: _crc(f"{c}|{j.get('trip_id')}|wound"))
    names = []
    for c in picks:
        if len(names) >= count:
            break
        if c not in wounded:
            wounded.append(c)
            names.append(c)
    party["wounded"] = wounded
    return names


def _names_of(conn, cids):
    if not cids or conn is None:
        return [c[:8] for c in cids or []]
    out = []
    for c in cids:
        r = conn.execute("MATCH (c:Character {id: $id}) RETURN c.name", {"id": c})
        out.append(r.get_next()[0] if r.has_next() else c[:8])
    return out


def _maybe_road_deaths(conn, j, hurt, key, effects):
    """Steel on the road sometimes kills (death epic M3; heir epic A3: the
    road may kill the player as well; for NPC parties the leader is still
    spared so a leaderless visit does not strand the guest ledger)."""
    if conn is None or not hurt:
        return []
    try:
        from db.lifecycle_engine import ROAD_DEATH_P
    except Exception:
        return []
    is_player = bool(j.get("is_player"))
    party = j.get("party") or {}
    leader = party.get("leader") or j.get("char_id")
    # a servant sent alone on the lord's errand (db/errand_journey) IS the leader of his one-man
    # party: without the exception a lone traveller could never die on the road
    lone = j.get("kind") == "servant_errand"
    dead = [c for c in hurt
            if (is_player or c != leader or lone)
            and _crc(f"{key}|mortal|{c}") % 100 < ROAD_DEATH_P * 100]
    dead.sort(key=lambda c: 1 if c == leader else 0)
    for c in dead:
        _road_death(conn, j, c, effects)
    return dead


def _road_death(conn, j, cid, effects):
    name = _names_of(conn, [cid])[0]
    party = j.get("party") or {}
    leader = party.get("leader") or j.get("char_id")
    is_player_char = bool(j.get("is_player") and cid == leader)
    if not is_player_char:
        try:
            r = conn.execute(
                "MATCH (c:Character {id: $id}) WHERE 'Player' IN c.roles RETURN c.id",
                {"id": cid})
            is_player_char = r.has_next()
        except Exception:
            pass
    if not is_player_char:
        from db.journey_runtime import remove_from_party
        remove_from_party(j, cid)  # the live dict; the caller persists it
        # Carried to the next roof: the leg's inn/settlement, else the far gate —
        # kill() reads the location for the death event before severing it.
        dest = None
        try:
            from db.journey_runtime import current_stop
            stop = current_stop(j) or {}
            if stop.get("type") in ("inn", "settlement"):
                dest = stop.get("poi_id") or stop.get("id")
        except Exception:
            pass
        dest = dest or j.get("to")
        if dest:
            conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->() DELETE r",
                         {"id": cid})
            conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": dest})
    try:
        from db.drama_engine import now_abs
        from db.lifecycle_engine import _safe_kill
        _safe_kill(conn, cid, "road", now_abs(conn), None)
        effects.append(f"{name} took a wound that would not close; "
                       "they died on the road.")
        if is_player_char:
            # This live dict is the dead player's journey: the death engine has
            # already turned it (heir_travel.convert_dead_party) or ended it;
            # the caller must not save this copy back over that (Argon R1).
            j["dissolved"] = True
    except Exception as exc:
        print(f"[travel] road death failed ({cid}): {exc}")


# What an ambush does to the riders' inner state (2026-09-22). Before this, a
# bandit fight on the road touched nobody: steel drawn, blood spilled, and every
# soul rode on as easy as a morning in the solar ("Sounds like there should be
# a mood attached to an event like that"). The numbers are the BANDIT_* knobs
# at the top of this file. Per outcome:
#   stress          every rider still alive (affect.feel)
#   ease            every rider (needs.fill)
#   hurt_stress     MORE stress on each wounded rider, on top of `stress`
#   leader_ease / leader_purpose   the one who made the call
# Deterred ('Shapes in the treeline') moves nothing: no steel was drawn.
BANDIT_MOOD = {
    "paid":         {"leader_ease": BANDIT_PAID_LEADER_EASE},
    "won":          {"stress": BANDIT_WON_STRESS,
                     "leader_purpose": BANDIT_WON_LEADER_PURPOSE},
    "lost":         {"stress": BANDIT_LOST_STRESS, "ease": BANDIT_LOST_EASE,
                     "hurt_stress": BANDIT_WOUNDED_STRESS},
    "spurred":      {"stress": BANDIT_SPURRED_STRESS},
    "spurred_hurt": {"stress": BANDIT_SPURRED_HURT_STRESS,
                     "hurt_stress": BANDIT_WOUNDED_STRESS,
                     "leader_ease": BANDIT_SPURRED_HURT_LEADER_EASE},
}
BANDIT_MOOD_WHY = {
    "paid": "paid off bandits on the road",
    "won": "stood off bandits on the road",
    "lost": "came to blows with bandits on the road",
    "spurred": "spurred through a bandit ambush",
    "spurred_hurt": "spurred through a bandit ambush, not unmarked",
}
BANDIT_MOOD_LINE = {           # the player's party only: a true, useful line
    "lost": "The fight has left the party shaken.",
    "spurred_hurt": "The party rides on with nerves raw.",
}


def _bandit_mood(conn, j, outcome, leader, *, hurt=(), dead=(), felled=False,
                 effects=None):
    """Settle an ambush on the riders. The caller applies it ONCE per event
    key. Souls the road killed are skipped (they are already out of the
    party; `dead` is belt and braces). Never raises into resolve()."""
    spec = BANDIT_MOOD.get(outcome)
    if not spec or conn is None:
        return
    try:
        from db import drama_engine as _de
        from db.journey_runtime import party_cids
        from db import affect, needs
        now = int(_de.now_abs(conn))
    except Exception as e:
        print(f"[travel] road mood skipped: {e}")
        return
    why = BANDIT_MOOD_WHY.get(outcome, "bandits on the road")
    gone = set(dead or ())
    hurt = set(hurt or ()) - gone
    for cid in [c for c in party_cids(j) if c not in gone]:
        bump = int(spec.get("stress", 0))
        if cid in hurt:
            bump += int(spec.get("hurt_stress", 0))
        if bump:
            try:
                affect.feel(conn, cid, stress=bump, now_min=now, tag="travel",
                            why=why + ("; wounded" if cid in hurt else ""))
            except Exception as e:
                print(f"[travel] road mood (stress) skipped ({cid[:8]}): {e}")
        bars = {}
        ease = int(spec.get("ease", 0))
        if cid == leader:
            ease += int(spec.get("leader_ease", 0))
            purpose = int(spec.get("leader_purpose", 0))
            if felled and outcome == "won":
                purpose += BANDIT_FELLED_OUTLAW_PURPOSE
            if purpose:
                bars["purpose"] = purpose
        if ease:
            bars["ease"] = ease
        if bars:
            try:
                needs.fill(conn, cid, now, why=why, tag="travel", **bars)
            except Exception as e:
                print(f"[travel] road mood (bars) skipped ({cid[:8]}): {e}")
    line = BANDIT_MOOD_LINE.get(outcome)
    if line and effects is not None and j.get("is_player"):
        effects.append(line)


def resolve(conn, j, ev, choice):
    """Apply a choice. Returns {narration, effects[], journal} and mutates j
    (resolved key, provisions, wounds, delay_min, state). Caller persists."""
    etype = ev["etype"]
    key = ev["key"]
    # A settled event is SETTLED (playtest 2026-09-22): a second resolve of
    # the same key — two POSTs racing off a double-click, a replay — used to
    # wound fresh riders, cut another quarter of the sacks and pay the band
    # again. Nothing below may run twice for one key.
    if key in (j.get("resolved") or []):
        if j.get("pending_event") and j["pending_event"].get("key") == key:
            j["pending_event"] = None
        return {"narration": "The road goes on.", "effects": [], "resolved": True}
    leader = (j.get("party") or {}).get("leader") or j["char_id"]
    size = _party_size(j)
    # 2026-09-17: NPC noble journeys carry 'npc_visit' or 'npc_return' (noble_travel.py);
    # they have a leader purse and retinue, so bandit payoffs and tolls spend
    # through auto_policy instead of falling to the no-purse stand/wait path.
    # (2026-11-10) 'home_ride': a soul riding home alone from a town (db/ride_home).
    is_party = j.get("kind") in ("party", "npc_visit", "npc_return", "merchant_return",
                                 "home_ride")
    effects = []
    journal = None
    narration = "The road goes on."

    def delay(minutes, line=None):
        j["delay_min"] = round(float(j.get("delay_min", 0) or 0) + minutes, 1)
        effects.append(line or f"{round(minutes / 60)}h lost on the road.")

    if etype == "bandits" and j.get("kind") == "servant_errand":
        # A servant sent to collect the lord's order: robbed of the errand coin and the item, or let
        # pass (db/errand_journey.on_bandits). is_party is NOT widened for him: the coin he carries
        # is the lord's order money, not a purse to pay tolls or bandits from.
        from db import errand_journey
        eres = errand_journey.on_bandits(conn, j, ev) or {}
        narration = eres.get("narration") or narration
        effects.extend(eres.get("effects") or [])
        journal = eres.get("journal")
    elif etype == "bandits" and j.get("kind") in (
            "pilgrimage_run", "pilgrimage_return", "kin_visit_run", "kin_visit_return"):
        # Unarmed commoner pilgrim / kin visitor: slips aside off the road at a brief
        # delay instead of entering armed outlaw combat, burning coin, or taking wounds.
        delay(60, "1h lost waiting off the road.")
        narration = "Shapes move in the trees; the traveller slips aside until the road clears."
    elif etype == "bandits" and j.get("kind") in ("merchant_run", "merchant_return"):
        from db import merchant_travel
        ev_use = ev
        if _is_escorted_train(j):
            forced_m = str(ev.get("outcome") or ev.get("force") or "").lower().strip()
            if choice in ("stand_win", "stand-win"):
                ev_use = dict(ev, outcome="win")
            elif choice in ("stand_lose", "stand-lose"):
                ev_use = dict(ev, outcome="stand_lose")
            elif not forced_m or forced_m == "pay":
                esc_w = merchant_travel.escort_weight_of(conn, j)
                loss_p = merchant_travel.bandit_loss_p(esc_w)
                trip_id = str(j.get("trip_id") or "")
                idx = int(j.get("leg_index", 0) or 0)
                legs = j.get("itinerary") or []
                leg_no = int(
                    ev.get("leg")
                    or (legs[idx].get("leg") if 0 <= idx < len(legs) else idx + 1)
                    or 1
                )
                r_loss = merchant_travel.h01(f"mbandit_loss|{trip_id}|{leg_no}")
                ev_use = dict(ev, outcome=("win" if r_loss >= loss_p else "stand_lose"))
        mres = merchant_travel.on_bandits(conn, j, ev_use) or {}
        narration = mres.get("narration") or narration
        effects.extend(mres.get("effects") or [])
        journal = mres.get("journal")
    elif etype == "bandits":
        is_patrol = j.get("kind") == "knight_patrol"
        band = _band_size(ev)
        s = strength_of(conn, j)
        lots = _party_carried_lots(conn, j)
        total_lots = sum(int(x.get("n") or 0) for x in lots)
        forced = str(ev.get("outcome") or ev.get("force") or "").lower().strip()
        if choice in ("stand_win", "stand-win"):
            choice, forced = "stand", "win"
        elif choice in ("stand_lose", "stand-lose"):
            choice, forced = "stand", "lose"
        elif forced == "pay" and choice not in ("pay", "stand", "ride", "ride_on"):
            choice = "pay"
        elif forced in ("win", "stand_win", "stand-win", "lose", "stand_lose", "stand-lose") and choice not in ("pay", "stand", "ride", "ride_on"):
            choice = "stand"
        if total_lots > 0 and choice == "ride":
            choice = "stand"
        if is_patrol:
            choice = "stand"
        mood, hurt, dead, felled = None, [], [], False   # BANDIT_MOOD outcome
        if (not is_patrol and s >= BANDIT_FLAVOR_STRENGTH and not forced and ev.get("win") is None) or choice == "ride_on":
            narration = "The treeline keeps its secrets. The party rides on, hands near hilts."
            journal = "Shapes in the trees thought better of us on the road."
        elif choice == "pay" and total_lots > 0:
            import math
            from db import trade_engine as _te
            take_n = max(1, math.ceil(total_lots / 3))
            taken_n = _te.take_carried_lots(conn, leader, take_n, lots=lots)
            _note_lot_robbery(conn, j, ev)
            effects.append(
                f"Bandits took {taken_n} of your {total_lots} "
                f"{'lot' if total_lots == 1 else 'lots'}.")
            narration = ("They wave off your purse and unhitched a third of the "
                         "load instead. The road is suddenly empty again.")
            journal = (f"Gave up {taken_n} {'lot' if taken_n == 1 else 'lots'} "
                       "of goods to bandits for the road.")
            mood = "paid"
        elif choice == "pay":
            cost = PAYOFF_BASE + PAYOFF_PER_RANK * band
            gold = _gold_of(conn, leader) if conn is not None else 0
            if conn is not None and is_party and gold >= cost:
                _spend(conn, leader, cost)
                effects.append(f"You are {finance_model.fmt_lsd(cost)} poorer.")
                narration = ("Coin changes hands with elaborate courtesy on both sides. "
                             "The road is suddenly empty again.")
                journal = f"Paid {finance_model.fmt_lsd(cost)} to bandits rather than test them."
                mood = "paid"
            else:
                choice = "stand"  # an empty purse chooses for you
                effects.append("Your purse cannot meet their price.")
        if choice == "stand":
            if isinstance(ev.get("win"), bool):
                win = ev["win"]
            elif forced in ("win", "stand_win", "stand-win"):
                win = True
            elif forced in ("lose", "stand_lose", "stand-lose"):
                win = False
            else:
                win = _crc(f"{key}|clash") % 100 < max(10, min(90, int(round(35 + 6 * s - 4 * band))))
            if win:
                narration = ("Your line holds and shows its teeth. The band weighs the "
                             "arithmetic and scatters into the brush.")
                journal = "Bandits tried the road and found us harder than we looked."
                mood = "won"
                # The named wolf's head falls in the scrap (justice M5):
                # the same keyed pick that dressed the ambush — lawful
                # blood, through the one gate, and the writ dies with him.
                try:
                    from db import justice_engine as _je
                    _ocid, _oname = _je.pick_outlaw(conn, key)
                    if _ocid:
                        from db import death_engine as _dee
                        if _dee.kill(conn, _ocid, "slain_outlaw"):
                            felled = True
                            effects.append(
                                f"The wolf's-head {_oname} falls in the "
                                f"scrap — the shire will thank you for it.")
                            journal = (f"Fought off bandits and felled the "
                                       f"outlaw {_oname} on the road.")
                except Exception as _oe:
                    print(f"[travel] outlaw fell skipped: {_oe}")
                try:
                    from db import finance_engine as _fe
                    from db import finance_roads as _fr
                    _cid = _bandit_county(conn, j, ev)
                    if _cid and conn is not None:
                        _st = _fe._load_state(conn)
                        _fr.note_ambush_won(_st, _cid)
                        _fe._save_state(conn, _st)
                except Exception as _re:
                    print(f"[travel] ambush win note skipped: {_re}")
                if is_patrol and conn is not None:
                    try:
                        from db import knights as _kn
                        p_knights = list((j.get("party") or {}).get("knights") or []) or ([leader] if leader else [])
                        for kcid in p_knights:
                            _kn.on_patrol_fight_survived(conn, kcid, fight_key=key)
                        j.setdefault("bandit_fights", []).append({
                            "key": key,
                            "leg": ev.get("leg", 1),
                            "outcome": "won",
                            "band": band,
                        })
                    except Exception as _pe:
                        print(f"[travel] patrol win hook skipped: {_pe}")
            else:
                if total_lots > 0:
                    from db import trade_engine as _te
                    _te.delete_lot_items(conn, leader, [x["item_id"] for x in lots])
                    _note_lot_robbery(conn, j, ev)
                    effects.append(
                        f"All {total_lots} {'lot' if total_lots == 1 else 'lots'} "
                        "of goods taken by the bandits.")
                if conn is not None and leader:
                    try:
                        from db import book_espionage as _be
                        for _bn in _be.bandit_strip_books(conn, leader, key):
                            effects.append(f"The bandits tore {_bn} from your pack as they fled.")
                    except Exception as _be_exc:
                        print(f"[travel] book strip skipped: {_be_exc}")
                hurt = _wound(j, 1 + _crc(f"{key}|hurt") % 2)
                lost = max(1, int(j.get("provisions", 0)) // 4)
                j["provisions"] = max(0, int(j.get("provisions", 0)) - lost)
                names = ", ".join(_names_of(conn, hurt))
                effects.append(f"Wounded: {names}.")
                effects.append(f"A quarter of the provisions ({lost}) cut loose in the scrap.")
                narration = ("It comes to blows before it breaks. The band flees with a "
                             f"pack-load, and {names} will carry the marks of it.")
                journal = f"Fought off bandits on the road; {names} took wounds."
                mood = "lost"
                dead = _maybe_road_deaths(conn, j, hurt, key, effects)
                if is_patrol and conn is not None:
                    try:
                        from db import knights as _kn
                        p_knights = list((j.get("party") or {}).get("knights") or []) or ([leader] if leader else [])
                        dead_set = set(dead or ())
                        for kcid in p_knights:
                            if kcid not in dead_set:
                                _kn.on_patrol_fight_survived(conn, kcid, fight_key=key)
                            cur_men = _kn.lance_men(conn, kcid)
                            lost_men = max(1, min(cur_men, 1 + (_crc(f"{key}|lance_loss|{kcid}") % 2))) if cur_men > 0 else 0
                            new_men = _kn.set_lance_men(conn, kcid, max(0, cur_men - lost_men), why="patrol_beaten")
                            j.setdefault("party", {})["lance_men"] = int(new_men)
                        _kn.turn_patrol_home(conn, j, reason="beaten")
                        j.setdefault("bandit_fights", []).append({
                            "key": key,
                            "leg": ev.get("leg", 1),
                            "outcome": "lost",
                            "band": band,
                        })
                        effects.append("Beaten in the clash, the patrol loses men from its lance and turns for home.")
                    except Exception as _pe:
                        print(f"[travel] patrol loss hook skipped: {_pe}")
        elif choice == "ride":
            through = _crc(f"{key}|spur") % 100 < (70 if j.get("mode") != "foot" else 35)
            if through:
                narration = ("Heels down, heads low — the party bursts through before a "
                             "hand can catch a bridle. Curses fade behind you.")
                journal = "Rode straight through a bandit toll and never slowed."
                mood = "spurred"
            else:
                hurt = _wound(j, 1)
                names = ", ".join(_names_of(conn, hurt))
                effects.append(f"Wounded: {names}.")
                narration = (f"A thrown cudgel finds {names} on the way through. You are "
                             "clear — but not unmarked.")
                journal = f"Broke through bandits on the road; {names} was hurt."
                mood = "spurred_hurt"
                dead = _maybe_road_deaths(conn, j, hurt, key, effects)
        if mood:
            try:
                _bandit_mood(conn, j, mood, leader, hurt=hurt, dead=dead,
                             felled=felled, effects=effects)
            except Exception as _me:
                print(f"[travel] road mood skipped: {_me}")
    elif etype == "trader":
        if choice == "buy":
            cap = int(j.get("provision_cap", 0) or 0)
            have = int(j.get("provisions", 0))
            want = max(0, cap - have)
            gold = _gold_of(conn, leader) if conn is not None else 0
            bought = min(want, gold) if is_party else want
            if bought > 0 and conn is not None and is_party:
                _spend(conn, leader, bought)
                j["provisions"] = have + bought
                effects.append(f"{bought} person-days of provisions bought for {finance_model.fmt_lsd(bought)}.")
                narration = "Sacks change sides of the road; both parties part satisfied."
                journal = f"Bought {bought} days of provisions from a road trader."
            else:
                narration = "The trader's prices meet your empty purse; you part with a shrug."
        elif choice == "news":
            line = _destination_news(conn, j)
            effects.append("News of the road ahead.")
            narration = f'The trader leans on the wheel and talks. "{line}"'
            journal = f"A trader on the road said: {line}"
            if _crc(f"{key}|trinket") % 100 < 40:
                effects.append("A small trinket thrown in for the company.")
        else:
            narration = "A nod between travellers, and the road takes you opposite ways."
    elif etype == "weather":
        if choice == "shelter":
            delay(240, "The afternoon is lost to the storm.")
            narration = ("Cloaks up under a leaning oak while the worst of it hammers "
                         "past. Dry, at least.")
            journal = "Sheltered from a storm on the road."
        else:
            delay(90, "An hour and a half lost to the mire.")
            narration = "You push into it. The road fights every mile, but yields."
            journal = "Pushed through foul weather on the road."
    elif etype == "lame_horse":
        ev_mode = j.get("mode", "horse")
        horse = j.get("horse") if isinstance(j.get("horse"), dict) else None
        h_name = (horse.get("given_name") or horse.get("name") or "").strip() if horse else ""
        if choice == "press":
            worse = _crc(f"{key}|worse") % 100 < 40
            if worse:
                delay(240, "It worsens by the mile — four hours lost.")
                if ev_mode == "horse" and conn is not None and horse and horse.get("item_id"):
                    try:
                        from db import stables as _st_lh
                        today_ord = _st_lh._today_ord(conn) or int(j.get("depart_day") or 0)
                        if today_ord > 0:
                            until_day = today_ord + 3
                            if _st_lh.mark_horse_lame(conn, horse["item_id"], until_day):
                                horse["lame_until_day"] = until_day
                                horse["is_lame"] = True
                                lbl = h_name or "Your mount"
                                effects.append(f"{lbl} will be lame for three days.")
                                journal = f"Pressed on when {lbl} pulled up lame; the horse needs three days' rest."
                    except Exception as exc:
                        print(f"[travel] mark_horse_lame skipped: {exc}")
                narration = (f"You press on, and {h_name} pays for it twice over by dusk."
                             if (ev_mode == "horse" and h_name)
                             else "You press on, and pay for it twice over by dusk.")
            else:
                narration = "You press on, and luck holds it together."
                journal = "Trouble in the column shaken off without cost."
        else:
            delay(120, "Two hours lost to the repair.")
            narration = "Done properly, it holds. The column moves again."
            journal = "Halted two hours for repairs on the road."
    elif etype == "omen":
        narration = ("The crows do not startle as you pass."
                     if choice == "ride_past"
                     else "Fingers move in the old sign; the crossroads falls behind.")
        journal = "Passed a gallows-tree at the crossroads; the crows watched."
    elif etype == "crossing":
        cres = _crossing(conn, j, ev, choice=choice)
        narration = cres.get("narration") or narration
        effects.extend(cres.get("effects") or [])
        journal = cres.get("journal")
    elif etype == "tollgate":
        # The rate and the words come by kind (db/tolls.py). Paid coin reaches
        # the treasury of the county the toll stands in — the itinerary row
        # carries it; a row without one (a journey planned before toll houses)
        # pays into thin air, as every toll once did. Everyone pays: there is
        # no rank to assert (phase 4b). After a keeper parley the flag on the
        # event (toll_outcome) decides what may be chosen.
        toll = ev.get("data") or {}
        kind = _toll_kind_of(toll)
        name = toll.get("name") or "the toll house"
        base_cost = tolls.per_head(toll) * size
        state = ev.get("toll_outcome") or {}
        outcome = state.get("outcome")
        fmt = finance_model.fmt_lsd
        if choice == "speak":
            # The keeper parley is the client's (travel_column + the chat);
            # it settles the flag, never the event.
            return {"narration": "", "effects": [], "resolved": False}
        # A choice the flag no longer offers (a stale chip, "rank" from an
        # older client) is read as the one it does.
        if outcome in ("free", "bribed", "paid"):
            choice = "ride_through"
        elif outcome == "fight":
            choice = "pay_double" if choice in ("pay", "pay_double") else "turn_back"
        elif choice not in ("pay", "wait"):
            choice = "pay"
        if choice == "ride_through":
            if outcome == "free":
                narration = "The keeper lifts the bar, and the column rides through."
                journal = f"Passed {name} without paying, on the keeper's say."
            elif outcome == "bribed":
                narration = "The keeper pockets what was offered and waves the column on."
                journal = f"Bribed the keeper at {name}."
            else:
                narration = "The keeper counts the coin into the box and lifts the bar."
                journal = f"Paid {fmt(int(state.get('cost') or 0))} at {name}."
        if choice == "pay_double":
            # PLACEHOLDER: a real toll-house fight replaces this.
            cost = 2 * base_cost
            gold = _gold_of(conn, leader) if conn is not None else 0
            if conn is not None and is_party and gold >= cost:
                # ONE transfer, leader -> the county's Count (tolls.credit_treasury)
                tolls.credit_treasury(conn, toll.get("county"), cost, payer=(purse.CHAR, leader))
                effects.append(f"Toll paid: {fmt(cost)}.")
                narration = ("You pay double under the guards' eyes. Word of this "
                             "will reach the lord of the county.")
                journal = f"Paid double at {name} after a quarrel with the keeper."
                _toll_quarrel(conn, toll, leader)
            else:
                choice = "turn_back"
                effects.append("The purse cannot meet the toll.")
        if choice == "turn_back":
            # PLACEHOLDER: a real toll-house fight replaces this.
            delay(360)
            narration = "You turn the column about and look for another road. Six hours lost."
            journal = f"Turned back from {name} after a quarrel with the keeper."
            _toll_quarrel(conn, toll, leader)
        if choice == "pay":
            haggled = outcome == "haggled"
            cost = tolls.owed(state, size) if haggled else base_cost
            gold = _gold_of(conn, leader) if conn is not None else 0
            if j.get("kind") == "merchant_run":
                heads = max(size, 1 + max(0, int((j.get("cargo") or {}).get("escort") or 0)))
                m_cost = tolls.per_head(toll) * heads
                # No coin moves here: merchant_travel.pay_route_tolls already pays every toll on
                # a merchant train's itinerary from its payer, so this beat is narration only.
                effects.append(f"Toll paid: {fmt(m_cost)}.")
                narration = "Coins count into the keeper's box; the bar swings up."
                journal = f"Paid {fmt(m_cost)} at {name}."
            elif conn is not None and is_party and gold >= cost:
                tolls.credit_treasury(conn, toll.get("county"), cost, payer=(purse.CHAR, leader))
                effects.append(f"Toll paid: {fmt(cost)}.")
                if haggled:
                    narration = "Coin is counted out at the agreed price; the bar swings up."
                    journal = f"Paid {fmt(cost)} at {name}, after haggling."
                elif kind == "ferry":
                    narration = ("The fare drops into the ferryman's box; the raft takes the "
                                 "carts aboard and he hauls you over on the rope.")
                    journal = f"Paid {fmt(cost)} at {name}."
                elif kind == "bridge":
                    narration = ("Coins drop into the keeper's box; the chain comes down "
                                 "and hooves ring on the bridge.")
                    journal = f"Paid {fmt(cost)} at {name}."
                elif kind == "road":
                    narration = ("The clerk notches the tally and counts the coin twice; "
                                 "the barrier lifts.")
                    journal = f"Paid {fmt(cost)} at {name}."
                else:
                    narration = "Coins count into the keeper's box; the bar swings up."
                    journal = f"Paid {fmt(cost)} at the pass tollgate."
            else:
                choice = "wait"
                effects.append("The purse cannot meet the toll.")
        if choice == "wait":
            delay(240, "Four hours lost at the gate.")
            if kind == "ferry":
                narration = ("No fare, no crossing. You wait on the landing until the "
                             "ferryman's boy takes the rope and asks for nothing.")
                journal = f"Waited out the watch at {name}."
            elif kind == "bridge":
                narration = ("No coin, no crossing. You wait out the keeper's watch; "
                             "the next keeper is less particular.")
                journal = f"Waited out the watch at {name}."
            elif kind == "road":
                narration = ("You wait the watch out by the barrier. The next clerk "
                             "cannot find the tally, and waves you on.")
                journal = f"Waited out the watch at {name}."
            else:
                narration = ("You wait the watch out. The new keeper is younger, "
                             "and less interested.")
                journal = "Waited out the watch at the pass tollgate."
    elif etype == "border":
        b = ev.get("data") or {}
        realm = b.get("to_name") or "the next realm"
        tier = int(j.get("tier", 1))
        if b.get("stance") == "closed":
            if choice == "bribe":
                cost = PAYOFF_BASE + PAYOFF_PER_RANK * tier
                gold = _gold_of(conn, leader) if conn is not None else 0
                if conn is not None and is_party and gold >= cost:
                    taken = _crc(f"{key}|bribe") % 100 < 55
                    _spend(conn, leader, cost if taken else cost // 2)
                    if taken:
                        effects.append(f"{finance_model.fmt_lsd(cost)}, quietly.")
                        narration = ("The spears uncross with ceremony. Nobody saw "
                                     "anything, least of all the marker stone.")
                        journal = f"Bought passage through {realm}'s closed border."
                    else:
                        effects.append(f"{finance_model.fmt_lsd(cost // 2)} gone for nothing.")
                        delay(720, "Half a day camped at the marker.")
                        narration = ("They take the half you offered first — and then "
                                     "remember their duty. You camp in sight of the stone "
                                     "until a rider brings leave to pass.")
                        journal = f"Turned back at {realm}'s border; passage came only with the dawn rider."
                else:
                    choice = "wait_papers"
                    effects.append("No coin to weight a palm with.")
            if choice == "wait_papers":
                delay(720, "Half a day lost at the border.")
                narration = ("You camp at the marker. Toward evening a rider comes down "
                             "from the watch-fort with grudging leave to pass.")
                journal = f"Held half a day at {realm}'s closed border before leave came."
        else:
            if choice == "state_business":
                carried = _crc(f"{key}|carry") % 100 < 35 + 15 * tier
                if carried:
                    narration = ("Your name lands. The watch finds somewhere else "
                                 "to look, and the road is yours.")
                    journal = f"Talked the party across the {realm} border on name and rank."
                else:
                    delay(120, "Two hours of questions.")
                    narration = ("The sergeant is thorough and enjoys it. Two hours of "
                                 "questions with known answers.")
                    journal = f"Questioned at the {realm} border and let through."
            elif choice == "escort":
                gold = _gold_of(conn, leader) if conn is not None else 0
                if conn is not None and is_party and gold >= BORDER_ESCORT_GOLD:
                    _spend(conn, leader, BORDER_ESCORT_GOLD)
                    effects.append(f"Escort fee: {finance_model.fmt_lsd(BORDER_ESCORT_GOLD)}.")
                    narration = ("A bored spearman rides the first mile with you and "
                                 "calls it an escort. The fee stays at the border.")
                    journal = f"Paid an escort fee at the {realm} border."
                else:
                    delay(120, "Two hours of questions.")
                    narration = "No fee, so: questions. Two hours of them."
                    journal = f"Questioned at the {realm} border and let through."
            else:
                delay(120, "Two hours lost at the border.")
                narration = ("You wait. Watches change, interest wanes, and the road "
                             "opens of its own accord.")
                journal = f"Waited out the watch at the {realm} border."

    resolved = list(j.get("resolved") or [])
    if key not in resolved:
        resolved.append(key)
    j["resolved"] = resolved
    j["pending_event"] = None
    if j.get("state") == "event":
        j["state"] = "riding"

    if journal and j.get("is_player") and not (
        etype == "bandits" and j.get("char_id") in (dead or ())
    ):
        try:
            import player_api
            # 2026-09-17: road event memories should file under where the event
            # happened, not the departure gate. Use the current leg's waypoint/POI
            # from current_stop, or edge destination if the row carries an edge;
            # fall back to j["from"] when journey_runtime yields no node.
            loc_id = None
            try:
                from db.journey_runtime import current_stop
                stop = current_stop(j) or {}
                if stop.get("type") in ("inn", "settlement"):
                    loc_id = stop.get("poi_id") or stop.get("id")
            except Exception:
                pass
            if not loc_id:
                # A journey row carries no "edge"; the itinerary's legs do
                # ("edges": [[from, to], ...], travel_model.build_itinerary).
                # A wild-camp event files under the current leg's last node.
                try:
                    from db.journey_runtime import _leg_at
                    leg = _leg_at(j) or {}
                    edges = leg.get("edges") or []
                    if edges and len(edges[-1]) >= 2 and edges[-1][1]:
                        loc_id = edges[-1][1]
                except Exception:
                    pass
            loc_id = loc_id or j.get("from")
            player_api._write_player_memory(
                j["char_id"], journal + ("" if journal.endswith(".") else "."),
                loc_id=loc_id, dedup_key=f"{key}_journal")
        except Exception as e:
            print(f"[travel] event journal skipped: {e}")

    return {"narration": narration, "effects": effects, "resolved": True}


def _destination_news(conn, j):
    """A line of news from the direction the trader came from — one fresh
    public deed the trader's place knows, road-flavor otherwise."""
    try:
        from db import deeds, drama_engine, word, word_spread
        import player_api
        pid = (j.get("party") or {}).get("leader") or j.get("char_id")
        g_date, g_time, _d, _t = player_api._game_clock()
        now_min = ((g_date.toordinal() * 1440 + g_time)
                   if g_date else drama_engine.now_abs(conn))
        day_ord = max(1, int(now_min) // 1440)
        lo = int(now_min - word_spread._news_days() * 1440)
        dest = j.get("to") or j.get("from") or ""
        _place, present = (word_spread._souls_at(conn, dest, day_ord)
                           if dest else ("", []))
        if present:
            q = ("MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                 "WHERE c.id IN $ids AND d.minute >= $lo AND d.minute <= $hi "
                 "AND coalesce(d.part_of, '') = '' "
                 "RETURN c.id, d.id, d.kind, d.minute, d.severity, d.facts, "
                 "d.victim_id, d.crime_key, d.origin, d.text, r.via "
                 "ORDER BY d.id, c.id")
            params = {"ids": present, "lo": lo, "hi": int(now_min)}
        else:
            q = ("MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                 "WHERE d.minute >= $lo AND d.minute <= $hi "
                 "AND coalesce(d.part_of, '') = '' "
                 "RETURN c.id, d.id, d.kind, d.minute, d.severity, d.facts, "
                 "d.victim_id, d.crime_key, d.origin, d.text, r.via "
                 "ORDER BY d.id, c.id LIMIT 48")
            params = {"lo": lo, "hi": int(now_min)}
        res = conn.execute(q, params)
        cands = []
        seen = set()
        while res.has_next():
            (teller, did, kind, minute_, sev, facts, victim, crime,
             origin, dtext, via) = res.get_next()
            if (not did or did in seen or teller == pid
                    or (via or "") in deeds.UNKNOWN_DOER_VIAS):     # FR13 N9
                continue
            if pid and deeds.via_of(conn, pid, did):
                seen.add(did)
                continue
            d = word_spread._deed_from_row(
                did, kind, minute_, sev, facts, victim, crime, origin)
            if word_spread._publicity(d) != "public":
                continue
            if word_spread._fresh_mult(d, now_min) <= 0:
                continue
            seen.add(did)
            cands.append((did, teller, d, dtext or ""))
        if cands:
            did, teller, d, dtext = cands[
                _crc(f"{j.get('trip_id')}|news") % len(cands)]
            inv = deeds.cast_bulk(conn, [did]).get(did, [])
            raw_line = word_spread._lord_fact(conn, did, inv) or dtext
            line = word.render(conn, raw_line, viewer=pid) if raw_line else ""
            if pid:
                deeds.learn(conn, pid, did, "told", int(now_min),
                            source=teller or "")
            if line:
                return line
    except Exception as e:
        print(f"[travel] trader news fell back to flavor: {e}")
    flavor = [
        "Roads are dry to the south, and the fords low.",
        "Wool prices have gone mad at the coast, mark me.",
        "They hanged two cutpurses at the last assizes; the road is the safer for it.",
        "A wedding at some great house ahead — every inn bed spoken for.",
    ]
    return flavor[_crc(f"{j.get('trip_id')}|flavor") % len(flavor)]
