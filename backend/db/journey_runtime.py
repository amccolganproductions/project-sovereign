"""Party journey runtime — advancing v2 journeys tick by tick.

The journeys blob on GameState is owned by tick_engine; this module holds the
pure(ish) v2 logic it dispatches to: piecewise position along day legs,
overnight pauses that swallow wall-clock minutes without moving the party,
provision consumption, and whole-party arrival. Legacy (no "v") rows never
reach these functions.
"""
import math

from db.travel_model import (BREAK_CAMP_MIN, NOON_MINUTE, NOON_REST_MIN,
                             RIDING_MINUTES_PER_DAY, WAKE_MINUTE,
                             WELL_FED_SPARE_DAYS)


def is_ship(j):
    """True for a PASSENGER voyage: the lord's own party aboard a ship (passage.embark writes
    mode "ship"). The merchant cogs are by_sea too but keep their own rhythm; this is the
    only mode that drops the horse's day (no noon rest, no break-camp hour)."""
    return isinstance(j, dict) and j.get("mode") == "ship"


def party_cids(j):
    """Every character riding in this journey, leader first."""
    party = j.get("party") or {}
    out = [party.get("leader") or j["char_id"]]
    out += list(party.get("companions") or [])
    out += list(party.get("knights") or [])
    out += list(party.get("guards") or [])
    seen, uniq = set(), []
    for c in out:
        if c and c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


def travelling_cids(journeys):
    """Union of all party members across active v2 journeys."""
    out = set()
    for j in journeys:
        if j.get("v") == 2:
            out.update(party_cids(j))
    return out


# Journey kinds that are NEVER the lord's own party. One list, read by is_player_journey and
# arrive_party's player test (servant_errand: a household servant sent to collect an order,
# db/errand_journey - he is not the lord party and his coming back is no arrival of the lord's).
NON_PLAYER_KINDS = ("knight_patrol", "npc_visit", "npc_return",
                    "merchant_run", "merchant_return", "home_ride", "servant_errand",
                    "pilgrimage_run", "pilgrimage_return", "kin_visit_run", "kin_visit_return")


def is_player_journey(j, player_cid=None):
    """True when `j` is the player's own v2 party journey (never an NPC visit,
    merchant train, or knight_patrol)."""
    if not isinstance(j, dict) or j.get("v") != 2:
        return False
    kind = j.get("kind") or ""
    if kind in NON_PLAYER_KINDS:
        return False
    if j.get("is_player"):
        return True
    if player_cid and not kind:
        leader = (j.get("party") or {}).get("leader") or j.get("char_id")
        if leader == player_cid or j.get("char_id") == player_cid:
            return True
    return False


def player_travelling_cids(journeys, player_cid=None):
    """Party members riding in the player's own v2 journey ONLY."""
    out = set()
    for j in journeys or ():
        if is_player_journey(j, player_cid=player_cid):
            out.update(party_cids(j))
    return out


def remove_from_party(j, cid):
    """Strike a soul from a journey's party and visit lists (a death on the
    road). Pure mutation of j — the caller persists."""
    party = j.get("party") or {}
    for key in ("companions", "knights", "guards", "wounded"):
        lst = party.get(key)
        if lst and cid in lst:
            party[key] = [x for x in lst if x != cid]
    v = j.get("visit")
    if v:
        for key in ("companions", "knights", "guards"):
            lst = v.get(key)
            if lst and cid in lst:
                v[key] = [x for x in lst if x != cid]
        (v.get("home_locs") or {}).pop(cid, None)
        (v.get("beds") or {}).pop(cid, None)


def party_frac(j):
    """Arc-length fraction along the path for a v2 journey (piecewise by leg)."""
    legs = j.get("itinerary") or []
    md = j.get("minutes_done", 0)
    if not legs:
        total = j.get("minutes_total") or 1
        return min(1.0, md / total)
    for leg in legs:
        if md <= leg["m1"] or leg is legs[-1]:
            span = (leg["m1"] - leg["m0"]) or 1.0
            t = max(0.0, min(1.0, (md - leg["m0"]) / span))
            return leg["f0"] + (leg["f1"] - leg["f0"]) * t
    return 1.0


def _leg_at(j):
    legs = j.get("itinerary") or []
    idx = max(0, min(len(legs) - 1, int(j.get("leg_index", 0))))
    return legs[idx] if legs else None


def siege_halts_auto(conn, j, leg, events):
    """PLAN_SALLY S1d: an AUTO journey never slips out of (or into) a leaguer on its own - the player decides. When
    this halt, or the next stop, lies inside an enclosure a non-attacker is shut out of, auto goes OFF and the halt is
    held like a played one (the sally_confirm gate waits at /continue). A runtime read of the live player journey:
    no siege, no change; NPC trips and replays never reach it."""
    if conn is None or not j.get("is_player") or is_ship(j):
        return False
    try:
        from db import war_leaguer as wl, war_engine as we
        sieges = wl._live_sieges(conn)
        if not sieges:
            return False
        legs = j.get("itinerary") or []
        nxt_i = int(j.get("leg_index", 0) or 0) + 1
        nstop = (legs[nxt_i].get("stop") if nxt_i < len(legs) else None) or {"type": "arrive"}
        nodes = [n for n in ((leg.get("stop") or {}).get("poi_id"),
                             j.get("to") if nstop.get("type") == "arrive" else nstop.get("poi_id")) if n]
        st = we._load_state(conn)
        for war, det, sg, fort in sieges:
            if wl.siege_side(conn, war, det, sg, fort) != "attacker" \
                    and any(wl.in_enclosure(conn, war, sg, n, st) for n in nodes):
                j["auto"] = False
                events.append("Skip to arrival is off: the leaguer's lines lie ahead, and this is for you to decide.")
                return True
    except Exception as exc:
        print(f"[journey] siege halt read skipped: {exc}")
    return False


def current_stop(j):
    """The stop the party is paused at (state == 'at_stop')."""
    leg = _leg_at(j)
    return (leg.get("stop") if leg else None) or {"type": "camp"}


def nights_ahead_after(j):
    """Nights still to be slept on the road AFTER tonight's: the legs past
    the current one that end at a halt rather than the gate."""
    legs = j.get("itinerary") or []
    idx = int(j.get("leg_index", 0) or 0)
    return sum(1 for leg in legs[idx + 1:]
               if (leg.get("stop") or {}).get("type") != "arrive")


def spare_after_tonight(j, prov_before, size):
    """Whole days' shares left in the sacks once tonight's supper is eaten
    from them and every night still ahead is covered (Generous provisions,
    2026-09-22). Read with `prov_before` — the sacks BEFORE tonight's
    decrement — and BEFORE the leg_index bump. None for an empty party.
    Can be negative: the sacks will not last the road."""
    size = int(size or 0)
    if size <= 0:
        return None
    return (int(prov_before or 0) - size) // size - nights_ahead_after(j)


def is_well_fed(spare):
    """A supper from sacks deep enough to eat well from (0 is a real value)."""
    return spare is not None and int(spare) >= WELL_FED_SPARE_DAYS


def hard_leg_index(j):
    """The index of the leg the party has just halted at the end of, when
    that leg was ridden hard (travel_model: RIDE HARD); else None. Read
    BEFORE the leg_index bump. Index 0 is a real answer."""
    legs = j.get("itinerary") or []
    if not legs:
        return None
    idx = max(0, min(len(legs) - 1, int(j.get("leg_index", 0) or 0)))
    return idx if legs[idx].get("hard") else None


def minutes_until_interrupt(j, budget):
    """Wall minutes this journey can consume before it must pause for the
    player (a road event, a non-auto overnight stop, or the ARRIVAL itself).
    None = no interrupt within budget. Pure read — the tick engine clamps its
    stride to this so the world clock never overshoots a vignette, an ambush
    or the destination's gate.

    It does NOT count a noon rest still owed on this leg (it has no clock to
    place one with), so while that rest is pending this UNDER-reports the wall
    minutes to the halt. That is safe in the only direction it matters: a
    stride is cut short of the vignette, never past it, and once the rest has
    been taken the number is exact again, so the evening still lands on the
    boundary minute (playtest 2026-09-17)."""
    if not j or j.get("v") != 2:
        return None
    if j.get("pending_event"):
        return None  # already paused; ticks are the player resting on purpose
    if j.get("state") == "at_stop":
        return None
    leg = _leg_at(j)
    if leg is None:
        return None
    delay = float(j.get("delay_min", 0) or 0)
    if j.get("auto"):
        # SKIP TO ARRIVAL STOPS AT THE GATE TOO (bug inbox 11-12: with 0.1 h of
        # road left, "Skip to arrival" ran 13:21 -> 01:21 — the client strides
        # 720 minutes, and this used to return None for any auto journey, so
        # the whole stride was spent and the party stepped down twelve hours
        # late). The steward still settles stops and road events himself, so
        # they are not interrupts; but a stride never runs past the END OF THE
        # CURRENT LEG. Every leg ends at a halt or at the gate, so the last
        # leg's stride lands on the arrival minute, and an earlier leg's lands
        # on its halt, where advance_party settles the night and the next
        # stride rides on. Same safe direction as below: short, never past.
        at = delay + max(0.0, leg["m1"] - j["minutes_done"])
        return at if at < budget else None
    from db import travel_events
    nxt = travel_events.next_interruption(j, leg)
    if nxt is not None:
        at = delay + max(0.0, nxt["minute"] - j["minutes_done"])
        return at if at < budget else None
    # THE LAST LEG HALTS LIKE ANY OTHER (playtest 2026-09-17). This used to
    # return None for an {"type": "arrive"} stop — "arrivals complete
    # mid-stride, legacy-style" — so the final leg was the one leg the tick
    # engine never truncated. A ride-hard stride is 720 minutes: with six
    # hours of road left the party rode 15:01 straight through to 02:01 and
    # stepped down at two in the morning, ten hours of world clock spent
    # standing at a gate. Everything hung off the end of that stride went
    # with it — player_needs.road_pass paid the night's wake credit at 14:01
    # instead of dawn. An arrival is a halt; the clock stops at it.
    at = delay + max(0.0, leg["m1"] - j["minutes_done"])
    return at if at < budget else None


def advance_party(j, minutes, events, clock_end_min, conn=None, rem_out=None):
    """Advance a v2 journey by `minutes` of wall time.

    Riding minutes accrue while state == 'riding'; overnight rest converts
    into delay_min that swallows wall minutes without moving the party, so a
    3-day ride really spans three days of world clock. A non-auto journey
    PAUSES at each overnight stop and at each road event ('stopped') — the
    tick engine truncates its stride to land exactly there. Auto journeys
    resolve stops AND events themselves (steward's policy; costs still land).
    Returns 'arrived' | 'stopped' | 'riding'.

    The riding day is laid over the wall clock like a real one (playtest
    2026-09-17): the party is awake at WAKE_MINUTE but rides an hour later
    (BREAK_CAMP_MIN), and stands NOON_REST_MIN through midday, so eight saddle
    hours end at 17:00 and the "Dusk." line below is true. travel_model
    .eta_wall_minutes walks the same rhythm for the planner — change one and
    change the other.

    clock_end_min: minutes-since-midnight AFTER this tick (the tick engine
    advances the clock before journeys) — used to schedule wake-ups and to
    place the noon rest: the clock at any point in the stride is
    (clock_end_min - remaining) % 1440.
    """
    from db import travel_events

    if j.get("dissolved"):
        return "dissolved"
    if j.get("pending_event") or j.get("state") == "at_stop":
        return "stopped"  # paused for the player; the clock just passes

    remaining = float(minutes)
    while remaining > 0.5:
        delay = float(j.get("delay_min", 0) or 0)
        if delay > 0:
            eat = min(delay, remaining)
            j["delay_min"] = round(delay - eat, 1)
            remaining -= eat
            continue

        leg = _leg_at(j)
        if leg is None:
            take = min(max(0.0, float(j["minutes_total"]) - float(j["minutes_done"])), remaining)
            j["minutes_done"] = round(float(j["minutes_done"]) + take, 1)
            remaining -= take
            if j["minutes_done"] >= j["minutes_total"]:
                if rem_out is not None:
                    rem_out.append(max(0.0, remaining))
                return "arrived"
            return "riding"

        nxt = travel_events.next_interruption(j, leg)
        bound = leg["m1"] if nxt is None else min(leg["m1"], nxt["minute"])
        ride = min(remaining, bound - j["minutes_done"])

        # The noon rest (playtest 2026-09-17). Once per leg, marked by
        # leg_index so it can never fire twice, and taken as delay_min — wall
        # minutes swallowed where the party stands, NOT a state change: the
        # journey is still 'riding', which is what player_needs.road_pass
        # reads to tell a day in the saddle from a night at a halt.
        # The test is a CROSSING, not "past noon": `ride` can never exceed a
        # leg's riding minutes, so a short first day that sets out in the
        # afternoon has to_noon ~21h > ride and never rests. A leg whose
        # riding ends exactly at noon halts for the night instead.
        # A SHIP HAS NO HORSES TO REST (take-ship): the sea leg sails straight through the noon
        # hour, so a sailing day is the leg's own 480 minutes and nothing more.
        leg_idx = int(j.get("leg_index", 0))
        if ride > 0 and j.get("noon_rest_leg") != leg_idx and not is_ship(j):
            to_noon = (NOON_MINUTE - (clock_end_min - remaining)) % 1440
            if to_noon <= 0.5:
                j["noon_rest_leg"] = leg_idx
                j["delay_min"] = round(
                    float(j.get("delay_min", 0) or 0) + NOON_REST_MIN, 1)
                events.append(f"{j.get('char_name', 'The party')}'s party rests "
                              "the horses through the noon hour.")
                continue    # the loop head spends it against this stride
            if to_noon < ride:
                ride = to_noon      # ride up to noon; the rest falls next pass

        # THE LORD'S SEA RISK, rolled where a ship actually consumes sailing minutes (take-ship, F7):
        # past the delay (a night at the quay or a storm's lost day is eaten first), past the halt
        # (an at_stop journey returned at the top), once per calendar day. Every path that advances
        # a voyage comes through here, so none can skip it; a delay or a wreck it makes is the loop's.
        if ride > 0 and conn is not None and is_ship(j) and j.get("is_player"):
            try:
                from db import passage
                risk = passage.roll_on_sailing(conn, j, events, clock_end_min, remaining)
            except Exception as exc:
                print(f"[journey] passenger sea risk skipped: {exc}")
                risk = None
            if risk == "ashore":
                if rem_out is not None:
                    rem_out.append(max(0.0, remaining))
                return "arrived"        # cast ashore: j["to"] is the shore; the caller lands the party
            if risk == "delayed":
                continue                # the day lost is eaten at the loop head, then she sails

        m_before = j["minutes_done"]
        if ride > 0:
            j["minutes_done"] = round(j["minutes_done"] + ride, 1)
            remaining -= ride
            # Open borders wave the party through without breaking stride.
            for key, line in travel_events.flavor_crossings(j, m_before, j["minutes_done"]):
                j.setdefault("resolved", []).append(key)
                events.append(line)

        if nxt is not None and j["minutes_done"] >= nxt["minute"] - 0.25:
            if not j.get("auto"):
                pending = {k: nxt[k] for k in ("etype", "minute", "key", "leg") if k in nxt}
                if "data" in nxt:
                    pending["data"] = nxt["data"]
                j["pending_event"] = pending
                j["state"] = "event"
                who = j.get("char_name", "The party")
                events.append(f"The outriders signal a halt — something on the road ahead of {who}.")
                return "stopped"
            # Autopilot / NPC ledger trips: the steward decides; costs land.
            outcome = travel_events.resolve(conn, j, nxt, travel_events.auto_policy(nxt, j))
            for line in outcome.get("effects", []):
                events.append(line)
            if j.get("dissolved"):
                return "dissolved"
            continue

        if j["minutes_done"] < leg["m1"] - 0.5:
            continue  # tick exhausted mid-leg

        # Leg boundary reached.
        stop = leg.get("stop") or {"type": "arrive"}
        if stop["type"] == "arrive":
            if rem_out is not None:
                rem_out.append(max(0.0, remaining))
            return "arrived"

        who = j.get("char_name", "The party")
        if j.get("auto"):
            siege_halts_auto(conn, j, leg, events)
        if not j.get("auto"):
            # Hold for the evening vignette; /api/travel/continue resumes.
            j["state"] = "at_stop"
            if is_ship(j):
                events.append(f"Dusk. {who}'s ship lies to for the night, far from any shore.")
            elif stop["type"] == "inn":
                events.append(f"Dusk. {who}'s party reins in at {stop.get('name', 'a roadside inn')}.")
            elif stop["type"] == "settlement":
                events.append(f"Dusk. {who}'s party rides into {stop.get('name', 'a settlement')} as the light dies.")
            else:
                events.append(f"Dusk. {who}'s party halts to make camp beside the road.")
            # BOOKING ON ARRIVAL (Living Inn epic, phase G): the lord's party
            # takes the lodging it planned for the night and pays the house's
            # till, here, the one moment the journey enters its at-stop state.
            # Idempotent (the marker is stop["lodged"]); a purse too light for
            # the planned beds falls back to the loft, then to the taproom floor
            # (db/lodging.book_stay), and the line says so. Only the player's
            # own party — NPC ledger trips are rows, not people at a counter.
            if conn is not None and j.get("is_player") \
                    and stop["type"] in ("inn", "settlement"):
                try:
                    from db import lodging
                    rec = lodging.lodge_party_at_halt(
                        conn, j, stop, lodging.now_abs(conn) - int(remaining))
                    if rec and rec.get("slept") in ("beds", "taproom"):
                        events.append(lodging.halt_line(rec))
                except Exception as exc:
                    print(f"[lodging] booking on arrival skipped: {exc}")
            return "stopped"

        # Autopilot: consume provisions, sleep to 06:00, strike camp, ride on
        # at 07:00. until_wake is the hours ABED and nothing else — the
        # break-camp hour is delay, not sleep, and player_needs.road_pass pays
        # the steward's nights whole anyway (playtest 2026-09-17).
        size = len(party_cids(j))
        if j.get("is_player"):
            # What tonight's supper was worth, stamped for player_needs
            # .road_pass (b), which pays the steward's nights and pops it.
            # Read HERE because this is the one moment the sacks still hold
            # tonight's share and leg_index still names the leg just ridden:
            # road_pass used to read the POST-decrement sacks, so the night
            # they ran out it served a forage to a party that had eaten.
            # Hard legs ACCUMULATE, in case a stride ever spans two nights.
            prov_before = int(j.get("provisions", 0) or 0)
            old_fare = j.get("night_fare")
            hard_legs = list((old_fare or {}).get("hard_legs") or []) \
                if isinstance(old_fare, dict) else []
            if leg.get("hard"):
                hard_legs.append(int(j.get("leg_index", 0) or 0))
            j["night_fare"] = {
                "prov_before": prov_before, "size": size,
                "spare": spare_after_tonight(j, prov_before, size),
                "hard_legs": hard_legs,
            }
        j["provisions"] = max(0, int(j.get("provisions", 0)) - size)
        boundary_clock = (clock_end_min - remaining) % 1440
        until_wake = (WAKE_MINUTE - boundary_clock) % 1440 or 1440
        # No tents to strike aboard a ship: the sails go up at the wake (take-ship).
        j["delay_min"] = round(until_wake + (0 if is_ship(j) else BREAK_CAMP_MIN)
                               + float(stop.get("detour_min", 0) or 0), 1)
        j["leg_index"] = int(j.get("leg_index", 0)) + 1
        if is_ship(j):
            events.append(f"{who}'s ship rides out the night at sea.")
        elif stop["type"] == "inn":
            events.append(f"{who}'s party takes beds at {stop.get('name', 'a roadside inn')}.")
        elif stop["type"] == "settlement":
            events.append(f"{who}'s party passes the night in {stop.get('name', 'a settlement')}.")
        else:
            events.append(f"{who}'s party makes camp for the night beside the road.")
        if j["provisions"] <= 0:
            if j.get("is_player"):
                events.append("The provision sacks are empty; the party forages as it goes.")
            j["delay_min"] = round(j["delay_min"] + 120, 1)
    return "riding"


def _fort_above(conn, node_id, max_hops=6):
    """The Fortification at or above `node_id` (CONTAINS walked up), else None."""
    cur, seen = node_id, set()
    for _hop in range(max_hops):
        if not cur or cur in seen:
            return None
        seen.add(cur)
        res = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": cur})
        if not res.has_next():
            return None
        if res.get_next()[0] == "Fortification":
            return cur
        up = conn.execute(
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up.get_next()[0] if up.has_next() else None
    return None


def company_keeps_home(conn, cid, dest):
    """Does a rider of the LORD'S OWN party keep her LOCATED_IN anchor on
    arriving at `dest`? (Living Towns WP-B, bug inbox 2026-11-09.)

    An NPC's LOCATED_IN edge is her HOME ANCHOR, not her live position
    (move_engine's docstring): schedule_model._home_of reads it as home,
    roster.fort_roster enrolls her household by it, and the town pass counts
    as a town's resident whoever is LOCATED_IN one of its buildings. The live
    map (main.character_locations) is where she stands. Riding into Deepford
    Town with the lord re-pointed his sister's anchor at the Settlement, so
    she stopped belonging to her keep for as long as she was out.

    So, for the lord's company (AS CORRECTED 2026-11-10, see the note in the body):
      * a town or village (no Fortification above `dest`): the anchor TRAVELS
        with her, as on every journey (False);
      * a homecoming (her anchor already lies in a building inside the fort
        she is arriving at): nothing to re-point (True);
      * another lord's castle: re-anchored at the destination as before, so
        that house's roster feeds and beds its guests (False) — the castle
        case is unchanged, and the ride home re-anchors her as it always did.
        An anchor ON the fort node itself (a visit's anchor, or a household
        never materialized) is also left to the old re-anchoring, which
        lifts it into the keep (_arrival_company's "homecoming mend").
    An NPC's own journey (a guest who came to stay) never asks this."""
    # CORRECTED 2026-11-10 (the review of this epic's first night): in a town or
    # village the anchor DOES travel with her, as it does on every other journey.
    # The live map is not saved; on load every soul is re-seeded from her bed or
    # her LOCATED_IN edge (main.ensure_character_locations), and the off-screen
    # night, the Word and heir_travel all read the edge as "where she is". Keeping
    # it at the keep put her back in her bed on a reload while the lord stood in
    # the town, and rolled her into the keep's night while she slept at his inn.
    # What made her "move house" is answered where it arose instead:
    # schedule_model.resolve_schedule knows the lord's away company, and
    # home_anchor_at() below puts her back in her own building when she comes home.
    # So only the homecoming case below answers True.
    fort = _fort_above(conn, dest)
    if fort is None:
        return False
    res = conn.execute(
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
    anchor = res.get_next()[0] if res.has_next() else None
    return bool(anchor) and anchor != fort and _fort_above(conn, anchor) == fort


def home_anchor_at(conn, cid, dest):
    """The building `cid` LIVES in, when `dest` lies in the fort that holds her
    bed: the Structure above her SLEEPS_AT room. None when she has no bed there
    (a guest, a stranger, a soul with no bed).

    A rider coming home had her LOCATED_IN anchor on the place she rode back
    from; re-anchoring her on the bare fort node (all arrive_party knows) left
    her outside every building's roster. Her bed never moved: anchor her on the
    building that holds it."""
    # (review 2026-11-10) Home may be a TOWN house too: a town's own soul who
    # rode out with the lord comes home to a Settlement, not a fort. Compare
    # the PLACE (castle, town or village) that holds `dest` and her bed.
    place = _place_above(conn, dest)
    if place is None:
        return None
    res = conn.execute(
        "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
        "RETURN r.id ORDER BY r.id LIMIT 1", {"id": cid})
    bed = res.get_next()[0] if res.has_next() else None
    if not bed or _place_above(conn, bed) != place:
        return None
    node = bed
    for _ in range(4):
        res = conn.execute(
            "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
            "RETURN p.id, p.type ORDER BY p.id LIMIT 1", {"id": node})
        if not res.has_next():
            return None
        pid, ptype = res.get_next()
        if ptype == "Structure":
            return pid
        if ptype in _PLACE_TYPES:
            return None
        node = pid
    return None


_PLACE_TYPES = ("Fortification", "Settlement", "Village")


def _place_above(conn, node_id, max_hops=6):
    """The castle, town or village at or above `node_id` (CONTAINS walked up),
    else None."""
    cur, seen = node_id, set()
    for _hop in range(max_hops):
        if not cur or cur in seen:
            return None
        seen.add(cur)
        res = conn.execute("MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": cur})
        if not res.has_next():
            return None
        if res.get_next()[0] in _PLACE_TYPES:
            return cur
        up = conn.execute(
            "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
            "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up.get_next()[0] if up.has_next() else None
    return None


def company_at_liberty(conn, cids):
    """Those of `cids` who are FREE to be with the lord: alive, not lying in a
    gaol under a sentence, not in the stocks. (review 2026-11-10: a companion
    arrested in the town he was visiting was still "his company" to the night,
    the inn's counter, the planner and her own schedule, each of which would
    have walked her out of the cell.) A soul on a journey of her own is told
    apart by the callers' own road checks. A world whose punishment columns
    are not made yet holds nobody: everyone living is at liberty."""
    ids = sorted({c for c in (cids or ()) if c})
    if not ids:
        return set()
    try:
        from db import drama_engine as _de_lib
        now_min = int(_de_lib.now_abs(conn))
    except Exception:
        now_min = 0
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "RETURN c.id, coalesce(c.is_dead, false), "
            "coalesce(c.gaoled_until_day, 0), coalesce(c.stocks_until_min, 0) "
            "ORDER BY c.id", {"ids": ids})
        out = set()
        while res.has_next():
            cid, dead, gaol_day, stocks_min = res.get_next()
            if dead:
                continue
            if int(gaol_day or 0) > 0:   # set while she is held, 0 on release
                continue
            if now_min and int(stocks_min or 0) > now_min:
                continue
            out.add(cid)
        return out
    except Exception:
        try:
            res = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
                {"ids": ids})
            out = set()
            while res.has_next():
                out.add(res.get_next()[0])
            return out
        except Exception:
            return set(ids)


# How long the company that rode in with the lord keeps to his heels while he is
# AWAY from any castle (a town, a village, an inn): days, not the two hours of
# an ordinary tail. They came with him and they are his company until he rides
# on or sends them off; "a tail is patient, not eternal" (FOLLOW_MAX_MIN) is the
# rule for a soul who chose to follow, not for his own party.
COMPANY_AWAY_FOLLOW_MIN = 3 * 1440


def last_trip_company(conn):
    """(to_id, {cids}) of the lord's last completed trip: the companions, knights
    and guards who rode in with him (GameState.last_trip, written by
    tick_engine._player_arrival). ('', set()) when there is none. THE one store
    for "who is travelling with the lord"; a caller still checks the LIVE map
    for who is actually standing with him now."""
    import json
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.last_trip")
        raw = res.get_next()[0] if res.has_next() else None
        lt = json.loads(raw) if raw else {}
    except Exception:
        return "", set()
    if not isinstance(lt, dict) or not lt.get("to"):
        return "", set()
    cids = {c for c in (list(lt.get("companions") or [])
                        + list(lt.get("knights") or [])
                        + list(lt.get("guards") or [])) if c}
    return str(lt["to"]), cids


def lord_company_at(conn, place_id, *, locations=None, guards_only=False):
    """The souls who rode in with the lord on his last trip, when that trip
    ended at `place_id` OR a place `location_chain.one_ground` with it
    (castle_link), filtered by `company_at_liberty` and the live map
    (`location_chain.with_each_other`). Empty otherwise.
    With `guards_only=True`, returns only the placeholder guards of that trip
    (guards have no tails and stay in the lord's moving ring)."""
    import json
    if not place_id or conn is None:
        return set()
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.last_trip, g.journeys")
        row = res.get_next() if res.has_next() else None
        lt = json.loads(row[0]) if (row and row[0]) else {}
        journeys = json.loads(row[1]) if (row and row[1]) else []
    except Exception:
        return set()
    if not isinstance(lt, dict) or not lt.get("to"):
        return set()
    to_id = str(lt["to"])
    from db import location_chain as lc, idle_engine as _ie_lc

    def _site(node):
        p = lc.place_of_location(conn, node)
        if p:
            return p
        return _ie_lc._room_struct(conn, node) or str(node)

    target_place = _site(place_id)
    to_place = _site(to_id)
    if not lc.one_ground(to_place, target_place):
        return set()
    if guards_only:
        cids = sorted({c for c in (lt.get("guards") or []) if c})
    else:
        cids = sorted({c for c in (list(lt.get("companions") or [])
                                   + list(lt.get("knights") or [])
                                   + list(lt.get("guards") or [])) if c})
    if not cids:
        return set()
    free = set(company_at_liberty(conn, cids))
    away = travelling_cids(journeys if isinstance(journeys, list) else [])
    free -= away
    if not free:
        return set()
    if guards_only:
        try:
            r_ph = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND coalesce(c.is_placeholder, false) = true "
                "RETURN c.id ORDER BY c.id",
                {"ids": sorted(free)})
            ph = set()
            while r_ph.has_next():
                ph.add(r_ph.get_next()[0])
            free &= ph
        except Exception:
            pass
        if not free:
            return set()
    if locations is None:
        try:
            import tick_engine
            locations = tick_engine._get_locations() if tick_engine._get_locations else {}
        except Exception:
            locations = {}
    locs = locations or {}
    missing = sorted(cid for cid in free if locs.get(cid) is None)
    db_locs = {}
    if missing:
        try:
            r_loc = conn.execute(
                "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                "WHERE c.id IN $ids RETURN c.id, l.id ORDER BY c.id",
                {"ids": missing})
            while r_loc.has_next():
                cid_l, lid_l = r_loc.get_next()
                if cid_l not in db_locs:
                    db_locs[cid_l] = lid_l
        except Exception:
            pass
    loc_ok = {}
    out = set()
    for cid in sorted(free):
        loc = locs.get(cid)
        if loc is None:
            loc = db_locs.get(cid)
        if not loc:
            continue
        if loc not in loc_ok:
            if loc == place_id or loc == target_place:
                loc_ok[loc] = True
            else:
                loc_ok[loc] = bool(lc.one_ground(_site(loc), target_place))
        if loc_ok[loc]:
            out.add(cid)
    return out


def drop_from_last_trip(conn, cids):
    """Remove `cids` from the companions, knights and guards lists of
    GameState.last_trip (one read, one write only when something changed;
    every other key kept as it is; a missing or empty last_trip is left
    alone). Returns how many ids were removed."""
    import json
    drop = {c for c in (cids or ()) if c}
    if not drop:
        return 0
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.last_trip")
        raw = res.get_next()[0] if res.has_next() else None
        lt = json.loads(raw) if raw else None
    except Exception:
        return 0
    if not isinstance(lt, dict) or not lt:
        return 0
    removed = set()
    changed = False
    for key in ("companions", "knights", "guards"):
        if key not in lt or not isinstance(lt.get(key), list):
            continue
        before = lt[key]
        after = [c for c in before if c not in drop]
        if len(after) != len(before):
            removed.update(c for c in before if c in drop)
            lt[key] = after
            changed = True
    if not changed:
        return 0
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t",
                 {"t": json.dumps(lt)})
    return len(removed)


def arrive_party(conn, j, set_room, events):
    """The whole party steps off the road at the destination."""
    if j.get("kind") == "knight_patrol":
        from db import knights
        knights.on_patrol_arrival(conn, j, events=events, set_room=set_room)
        return
    to = j["to"]
    # On the lord's own journey a rider who is COMING HOME keeps her anchor
    # (company_keeps_home; tick_engine._arrival_company then sets it on her own
    # building). Everyone else is relocated whole, as on every journey — his
    # company in a town included (corrected 2026-11-10).
    _plr = is_player_journey(j)
    _leader = (j.get("party") or {}).get("leader") or j.get("char_id")
    for cid in party_cids(j):
        if _plr and cid != _leader:
            try:
                _keep = company_keeps_home(conn, cid, to)
            except Exception as e:
                print(f"[journey] home-anchor check failed for {cid}: {e}")
                _keep = False
            if _keep:
                if set_room:
                    set_room(cid, to)
                continue
        conn.execute(
            "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
            {"id": cid})
        conn.execute(
            "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"id": cid, "lid": to})
        if set_room:
            set_room(cid, to)

    if _plr or (bool(j.get("is_player")) and (j.get("kind") or "") not in NON_PLAYER_KINDS):
        try:
            from db import bodies as _bodies_arr, drama_engine as _de_arr
            _bodies_arr.clear_transient(
                conn, _bodies_arr.TRANSIENT_STOP_ROOMS, _de_arr.now_abs(conn))
        except Exception as e:
            print(f"[journey] transient bodies clear skipped: {e}")

    # Wounds taken on the road land on arrival, non-lethally — road DEATHS
    # happen at the event itself, through the death engine (travel_events).
    for cid in (j.get("party") or {}).get("wounded", []) or []:
        try:
            conn.execute(
                "MATCH (c:Character {id: $id}) "
                "SET c.health = CASE WHEN c.health - 25 < 15 THEN 15 ELSE c.health - 25 END",
                {"id": cid})
            from db import conditions
            now_min = 0
            if conn is not None:
                try:
                    from db import drama_engine as _de
                    now_min = int(_de.now_abs(conn))
                except Exception:
                    pass
            # A wreck wounds by the same path as the road (passage.roll_sea_risk marks it).
            _wrecked = bool(j.get("cast_ashore"))
            conditions.add(conn, cid, "wound", 3, now_min,
                           source="sea" if _wrecked else "road",
                           detail="shipwreck wound" if _wrecked else "road ambush wound",
                           hp_cost=0)
        except Exception as e:
            print(f"[journey] wound application skipped for {cid}: {e}")

    # Knights II K8: when the player's own journey arrives, the player learns
    # the martial of every knight who rode in that party via 'saw'.
    try:
        from db import knights as _kn, skills as _skills
        pid = _kn.player_id(conn)
        kind = j.get("kind") or ""
        party = j.get("party") or {}
        leader = party.get("leader") or j.get("char_id")
        is_plr = is_player_journey(j, player_cid=pid) or (
            bool(pid)
            and kind not in NON_PLAYER_KINDS
            and (bool(j.get("is_player")) or leader == pid or j.get("char_id") == pid)
        )
        if pid and is_plr:
            kn_set = set(party.get("knights") or [])
            other_cids = [c for c in party_cids(j) if c and c != pid and c not in kn_set]
            if other_cids:
                res = conn.execute(
                    "MATCH (c:Character) WHERE c.id IN $ids "
                    "AND 'Household Knight' IN c.roles RETURN c.id ORDER BY c.id",
                    {"ids": other_cids},
                )
                while res.has_next():
                    kn_set.add(res.get_next()[0])
            minute = int(j.get("minutes_done") or j.get("minutes_total") or 0)
            for kcid in sorted(kn_set):
                if kcid and kcid != pid:
                    _skills.learn_skill(conn, pid, kcid, "martial", "saw", minute)
    except Exception as e:
        print(f"[journey] learn_skill on arrival skipped: {e}")

    # OMNISCIENT toast removed (user, 2026-10-27): a stranger's arrival is
    # never a banner. The lord meets the guest with his own eyes, or the herald
    # announces them; only the lord's OWN party arriving is perceived.
    if j.get("is_player"):
        events.append(f"{j.get('char_name', 'A party')} arrives with their retinue.")


def splice_new_road(j, itinerary, borders, to_id, via=None):
    """EDIT ROUTE (playtest 2026-09-23): swap the road AHEAD of a halted party
    for a freshly built one, in place. MUTATES `j`; the caller persists.

    `j` must be halted at a night's stop (state 'at_stop'): leg_index names
    the leg just ridden, minutes_done sits at its m1, and current_stop(j) is
    tonight's halt. `itinerary` is travel_model.build_itinerary's result for
    the road FROM TONIGHT'S HALT to the new destination (its minutes and
    fractions start at 0), and `borders` its borders with their stances.

    What stays exactly as it was, and why:
      * every leg up to and INCLUDING tonight's (legs[:leg_index + 1]) — the
        road already ridden, and tonight's leg, whose `stop` dict is the one
        the evening's seating mutated (resolved_inn) and whose `hard` flag
        the night's toll reads (hard_leg_index);
      * leg_index, so /api/travel/continue at dawn bumps it onto the NEW first
        leg exactly as it would have onto the old next one, and the halt's
        seating key (trip_id, leg_index) and the night's journal dedup key do
        not move — nothing re-seats, nothing is written twice;
      * party, provisions, trip_id, mode, from, resolved, stash_rooms, night
        state: this function never touches them.

    What is rebuilt, and how it stays consistent:
      * the new legs are appended after tonight's, numbered on from it (the
        event dice are keyed by trip_id and leg NUMBER, so the new days roll
        their own events and none of the old road's resolved keys collide);
        their riding minutes (and their alternatives' minutes) are offset by
        tonight's m1, so minutes_done continues without a jump;
      * the path is the old path CUT at tonight's fraction (the road ridden),
        then the new road — joined by a straight line when the new road does
        not start on the cut (an inn set off the road, a camp routed from its
        nearest road node) — and every fraction, old and new, is re-expressed
        against the joined polyline. The new first leg starts its fraction at
        the cut itself, so the party rides the join instead of jumping it;
      * borders and tolls keep the already-ridden prefix of their lists (their
        resolved keys are list INDICES, so the prefix must keep its indices)
        and append the new road's, minute-offset the same way;
      * minutes_done snaps to tonight's m1, and minutes_total to the new end.
    """
    from db.travel_model import _cum_distances, _point_at_fraction

    legs = j.get("itinerary") or []
    if not legs:
        raise ValueError("journey has no itinerary to amend")
    idx = max(0, min(len(legs) - 1, int(j.get("leg_index", 0) or 0)))
    kept = [dict(l) for l in legs[:idx + 1]]
    offset = float(kept[-1]["m1"])
    cut_f = float(kept[-1].get("f1") or 0.0)

    old_path = [[float(p[0]), float(p[1])] for p in (j.get("path") or [])]
    new_path = [[float(p[0]), float(p[1])] for p in (itinerary.get("path") or [])]
    if len(new_path) < 2:
        raise ValueError("the new road has no path")

    # The road ridden: the old polyline up to tonight's fraction.
    if len(old_path) >= 2:
        cum = _cum_distances(old_path)
        old_len = cum[-1]
        ridden = cut_f * old_len
        prefix = [pt for pt, d in zip(old_path, cum) if d < ridden - 1e-9]
        prefix.append(list(_point_at_fraction(old_path, cum, cut_f)))
    else:
        old_len, ridden = 0.0, 0.0
        prefix = old_path[:1]

    # The join, then the new road.
    if prefix:
        gap = math.hypot(new_path[0][0] - prefix[-1][0], new_path[0][1] - prefix[-1][1])
    else:
        gap = 0.0
    if prefix and gap <= 1e-6:
        path = prefix + new_path[1:]
        gap = 0.0
    else:
        path = prefix + new_path
    new_len = _cum_distances(new_path)[-1]
    total = (ridden + gap + new_len) or 1.0

    for leg in kept:
        leg["f0"] = round(float(leg.get("f0") or 0.0) * old_len / total, 5)
        leg["f1"] = round(float(leg.get("f1") or 0.0) * old_len / total, 5)
    cut_at = ridden / total
    kept[-1]["f1"] = round(cut_at, 5)

    base_no = int(kept[-1].get("leg") or (idx + 1))
    ahead = []
    for k, src in enumerate(itinerary.get("legs") or []):
        leg = dict(src)
        leg["leg"] = base_no + 1 + k
        leg["m0"] = round(float(src["m0"]) + offset, 1)
        leg["m1"] = round(float(src["m1"]) + offset, 1)
        leg["f0"] = round((ridden + gap + float(src.get("f0") or 0.0) * new_len) / total, 5)
        leg["f1"] = round((ridden + gap + float(src.get("f1") or 0.0) * new_len) / total, 5)
        leg["alternatives"] = [
            {**a, "minute": round(float(a.get("minute") or 0.0) + offset, 1)}
            for a in (src.get("alternatives") or [])]
        ahead.append(leg)
    if not ahead:
        raise ValueError("the new road has no legs")
    ahead[0]["f0"] = round(cut_at, 5)
    ahead[-1]["f1"] = 1.0

    def _prefix_then(old, new):
        keep = []
        for row in old or []:
            if float(row.get("minute") or 0.0) > offset + 0.05:
                break
            keep.append(row)
        return keep + [{**row, "minute": round(float(row.get("minute") or 0.0) + offset, 1)}
                       for row in (new or [])]

    j["borders"] = _prefix_then(j.get("borders"), borders)
    j["tolls"] = _prefix_then(j.get("tolls"), itinerary.get("tolls"))
    j["itinerary"] = kept + ahead
    j["path"] = path
    j["minutes_done"] = offset
    j["minutes_total"] = int(round(ahead[-1]["m1"]))
    j["to"] = to_id
    j["via"] = via or None
    return j
