"""
war_leaguer.py — the leaguer: the siege the player STANDS IN (war epic M8).

The M7 siege ledger already decides everything — investment, the works,
storms, hunger, the fall. This module is the room the player stands in
while it happens to him: the storm gathering on the road, the PREPARE
chips, the barred gates, the daily texture of short commons and wall
watches, the walls-parley, his own sorties, the escalade at his
battlements, the final stand at the hall doors, and the keys given.

Doctrine, inherited whole from the field (war_field.py):

  * THE LEDGER NEVER LEARNS WHERE THE PLAYER IS STANDING — his acts land
    as idempotent keyed facts on the war detail (leaguer_prep, defied,
    setback, feast, relief), and the daily replay branches on those facts
    alone. Presence is read ONLY by the live arm hook and the HTTP layer.
  * Every roll is h01 on "purpose|war|day|..." keys.
  * Numbers never cross the API boundary; the walls speak in sentences.
  * A stale chip gets a canned deflection, never an error.
  * THE FALLING CASTLE CAPTURES, NEVER KILLS (v1 rule) — there is no
    death band anywhere in this module.
"""
import json

from db import war_engine as we
from db import war_field as wfd
from db import death_engine as de
from db import purse


# ---------------------------------------------------------------------------
# Knobs (registry: cached-crunching-gosling.md — FINAL at M11)
# ---------------------------------------------------------------------------

LEAGUER_SORTIE_COOLDOWN = 3        # days between the player's sorties
LEAGUER_SORTIE_P = 0.55            # + garrison/4000, keyed
LEAGUER_SORTIE_BITE = 8            # works undone by a made sortie
LEAGUER_SORTIE_GARRISON_COST = 0.10  # of the garrison, on a failed one
POSTERN_CAUGHT_P = 0.35            # the letter out by night, taken
FEAST_STRESS = -15
SORTIE_FAIL_STRESS = 5
POSTERN_CAUGHT_STRESS = 8
ESCALADE_STATION_MODS = {"walls": -10, "gatehouse": 0, "keep": +15}
ESCALADE_HELD_MOD = 15             # a thrown-back storm is a kinder day
ESCALADE_BAND_UNSCATHED = 55
ESCALADE_BAND_MINOR = 30
# Demand ladder rungs by the state of the works (progress fractions).
PARLEY_RUNGS = (0.35, 0.75)


# ---------------------------------------------------------------------------
# Content — canned by doctrine. Register: concrete, unliterary, 1066.
# ---------------------------------------------------------------------------

STORM_LINES = (
    "A rider comes in with his horse ruined and says what everyone below "
    "the walls is already saying: they are coming here. The reeve wants "
    "orders. Everyone wants orders.",
    "From the tower you can see the smoke of their cooking fires two "
    "valleys off, a brown smudge that does not move on. The road below "
    "the gate is full of handcarts coming in.",
)

PREP_LINES = {
    "provisions": "The carts go out and come back heavy: salt meat, hard "
                  "cheese, sacks of meal, a pen of complaining geese. The "
                  "cellarer chalks the tally on the undercroft door.",
    "levy_in": "The horn goes at midday and the county comes inside the "
               "walls — men with billhooks, boys with slings, wives with "
               "bundles. The courtyard is suddenly a village.",
    "relief": "The rider takes the letter inside his shirt, walks his "
              "horse out the north gate like a man on parish business, "
              "and is gone. Now it is done, and cannot be called back.",
}

INVEST_LINES = (
    "They come up the valley road in the forenoon and by dark the ring "
    "is closed: fires where the fields were, axes at work in the copse, "
    "and the gate barred with the beam that is never used. The post "
    "does not run. Nothing runs.",
)

LEAGUER_TEXTURE = (
    "On the wall-walk the watch changes with few words. Below, their "
    "camp has grown a street, and washing hangs in it.",
    "A stone comes over the wall at midmorning and breaks a roof-tile. "
    "By noon the children are trading pieces of it.",
    "The well rope went down further today before the bucket drank. "
    "The steward says nothing in front of the servants.",
    "Two of their men walked the ditch-line within bowshot, counting "
    "on their fingers. The wall archers let them count.",
    "In the undercroft the wounded man from the wall keeps asking if "
    "it is raining. It is not raining.",
    "Their engine knocks at the same hour every day, like a neighbor "
    "you have come to hate.",
)

RATION_LINES = (
    "The hall eats as it always ate; only the steward's face is thinner.",
    "Short commons: bread by weight now, and the ale watered. Nobody "
    "jokes about it twice.",
    "Boiled harness and nettle broth. The geese are long gone; the dogs "
    "look at nobody, and nobody looks at the dogs.",
)

PARLEY_DEMANDS = (
    "Open your gates, pay the passage of our host, and no roof burns. "
    "Keep them shut and we will speak again when you are hungrier.",
    "The terms are these: the keys, the plate in your hall, and your "
    "oath on the matter that brought us. Your people walk out with "
    "their hands and their lives.",
    "No terms now but the gate open and everything in it at our "
    "pleasure. You had terms when you had a wall worth the name.",
)

PARLEY_DEFY_LINES = (
    "You give your answer from the gatehouse, short enough that the "
    "men on the wall can carry it word for word the rest of their "
    "lives. Below, the herald wheels his horse without bowing.",
)

SORTIE_WIN_LINES = (
    "The postern opens on the dark of the moon and the yard-torches "
    "are doused. What comes back before dawn comes back laughing "
    "quietly, smelling of pitch — and behind them, in their camp, "
    "something burns that took a month to build.",
    "They go out at the dog-watch with blacked faces and come home "
    "over the wall by ropes, every man of them, while the enemy camp "
    "shouts at itself in the dark. The engine by the ditch is fired.",
)

SORTIE_LOSS_LINES = (
    "The postern party walks into a picket that should not have been "
    "awake. What comes back comes back carrying two men and leaving "
    "more, and the gate is barred behind them on the shouting.",
)

FEAST_LINES = (
    "You order the good casks up and the long tables set, and the hall "
    "eats like a wedding under the sound of their engine. It is waste, "
    "and it is the opposite of waste. Men go back to the wall singing.",
)

POSTERN_OUT_LINES = (
    "The letter goes out sewn into a drover's coat, through the postern "
    "at the change of the watch. You watch the dark eat him and stand "
    "there a while, listening for shouting that does not come.",
)

POSTERN_CAUGHT_LINES = (
    "Torches converge in the dark below the postern, and there is "
    "shouting, and then there is none. In the morning they parade a "
    "man's coat on a spear, slit open at the seam. They know you are "
    "asking for help now — and your man is theirs.",
)

ESCALADE_OPENERS = (
    "It starts before light: not the engine's knock but a hundred feet "
    "running, and the watch screaming LADDERS, LADDERS, and the whole "
    "castle turning over at once like a kicked hive.",
)

ESCALADE_STATION_LINES = {
    "walls": "You take the wall-walk with the men. It is all elbows and "
             "spear-shafts and the ladder-tops bobbing at the stone like "
             "things floating up out of a flood.",
    "gatehouse": "You stand over the gate, where it will be decided. The "
                 "ram comes up under a roof of hides, and the beam below "
                 "you jumps in its brackets at every blow.",
    "keep": "You bar the keep door and stand inside it with your family "
            "and the holy man, listening to your castle through the oak. "
            "It is the hardest station there is, whatever the men say.",
}

ESCALADE_HELD_LINES = {
    "walls": "The ladders come and the ladders go back, and the third "
             "time they go back they do not come again. The men on the "
             "wall lean on the stone and breathe. Below, the ditch is "
             "not empty.",
    "gatehouse": "The beam holds. The ram burns under its hides — pitch "
                 "and straw from the murder-hole — and burns the roof "
                 "off itself, and the men under it run. The beam holds.",
    "keep": "The noise climbs the stairs and stops at the door, and "
            "after a while the noise that comes through the oak is your "
            "own men's voices, calling that it is held, lord, it is "
            "held.",
}

ESCALADE_BREACH_LINES = {
    "walls": "The wall is lost a spear-length at a time, and then all "
             "at once. Someone has your arm, pulling you down the stair "
             "while their banners come over the parapet where you stood.",
    "gatehouse": "The beam cracks like weather. The gate opens the width "
                 "of a man, then the width of the world, and the yard "
                 "fills with them faster than thinking.",
    "keep": "You hear the yard go, then the hall, each door a little "
            "nearer, and the ones with you in the keep stop pretending "
            "not to count the doors that are left.",
}

# P11: the town wall (the siege's first stage) is lost; the men fall back behind the castle gate (fixed narration)
TOWN_WALL_LOST_LINE = ("The town wall is lost. The men come back through the streets and in under the castle "
                       "gate, and the gate is barred behind the last of them. The siege of the castle begins.")
# P11 F2: seeing out the day the town wall was lost (fixed narration, no voice)
TOWN_LOST_CLOSE_LINE = ("By dark the town below is theirs. On the castle wall the men count who came back and who "
                        "did not, and the watch is set for the second siege.")

FINAL_STAND_LINES = (
    "It ends at the hall doors, as it always ends. Their sergeants beat "
    "on the oak with pommels and shout terms through the crack: the "
    "sword given up, the household spared. Behind you the holy man is "
    "praying and your family is watching you.",
)

ENDING_GONE_LINES = (
    "At dawn the watch calls, and his voice cracks: their camp is "
    "coming down. By noon the road is a brown river of them, going "
    "away, and the gate opens on grass grown strange from not being "
    "walked on. The bells ring themselves hoarse.",
)

ENDING_KEYS_LINES = (
    "You send the keys down on a cushion, because that is how it is "
    "done, and stand in your own gate while they ride in. The terms "
    "hold: roofs unburned, the household untouched. What is taken is "
    "taken with a clerk writing it down, which is its own kind of "
    "sack.",
)

CAPTURED_CODA = (
    "They take your sword with a strange courtesy, as men handling "
    "something they expect to give back priced. There will be a ransom "
    "asked; until it is answered, their roof is yours."
)

HELD_GLORY_LINES = (
    "The men come off the wall black to the elbows and grinning like "
    "boys, and every one of them saw where you stood. That story is "
    "yours now for as long as these walls have people in them.",
)


def _pick(seq, key):
    return seq[int(we.h01(key) * len(seq)) % len(seq)]


# ---------------------------------------------------------------------------
# Finding the player's own siege — read-side helpers
# ---------------------------------------------------------------------------

def _player_loc_now(conn, pid):
    """Where the player physically stands right now (live journey stop-aware;
    None while riding between stops)."""
    if not pid:
        return None
    try:
        from db.schedule_model import _journey_of
        j = _journey_of(conn, pid)
        if j and j.get("v") == 2:
            if j.get("state") != "at_stop":
                return None
            from db.journey_runtime import current_stop
            return current_stop(j).get("poi_id")
    except Exception:
        pass
    row = we._one(conn, "MATCH (p:Character)-[:LOCATED_IN]->(n:LocationNode) "
                        "WHERE 'Player' IN p.roles RETURN n.id "
                        "ORDER BY n.id LIMIT 1")
    return row[0] if row else None


def _player_siege(conn):
    """(war, det, sg-or-None) for the player's defending siege or incoming
    storm — lowest war id; live unfallen sieges outrank storm/fallen wars.
    Matches sg['target_title'] in ptitles, war['goal_title'] in ptitles,
    a player fort named by sg['target_loc'], OR the player physically inside
    a besieged fort on the defending side."""
    pid, ptitles = we._player_and_titles(conn)
    tset = set(ptitles or ())
    if not pid and not tset:
        return None, None, None
    pforts = {f for t in tset for f in (we._county_fort(conn, t),) if f}
    ploc = _player_loc_now(conn, pid)
    st = we._load_state(conn)
    wars = [w for w in we.active_wars(conn) if w.get("status") == "raging"]
    for w in wars:
        if w.get("attacker_title") in tset:
            continue
        det = we._det(w["detail"])
        sg = det.get("siege") or None
        if not (sg and sg.get("invest_day") and not sg.get("fallen_day")):
            continue
        fort = siege_fort(conn, sg, w)
        tt = sg.get("target_title")
        if ((tt in tset) or (not tt and w.get("goal_title") in tset)
                or (fort and fort in pforts)
                or (fort and ploc and in_enclosure(conn, w, sg, ploc, st)
                    and siege_side(conn, w, det, sg, fort) == "defender")):
            return w, det, sg
    today = _today(conn)
    for w in wars:
        if w.get("attacker_title") in tset:
            continue
        det = we._det(w["detail"])
        sg = det.get("siege") or None
        if sg and sg.get("invest_day") and not sg.get("fallen_day"):
            continue
        if w.get("goal_title") in tset:
            return w, det, (sg if sg and sg.get("invest_day") else None)
        if not sg and tset:
            try:
                ha = (we._hosts_of(conn, w["id"]) or {}).get("attacker")
                if ha and ha.get("state") in ("camped", "marching", "besieging"):
                    from db import host_orders
                    oa = host_orders.effective_order(ha, today)
                    if (oa.get("target_title") in tset
                            or (oa.get("target_loc") and oa["target_loc"] in pforts)):
                        return w, det, None
            except Exception:
                pass
    return None, None, None


def _siege_county(conn, war, sg):
    """The county actually under this siege: target_loc / target_title when
    set (secondary or vassal county), else the war's goal county."""
    if sg:
        tloc = sg.get("target_loc") or (
            we._county_fort(conn, sg["target_title"]) if sg.get("target_title") else None)
        if tloc:
            c = we._county_of(conn, tloc)
            if c:
                return c
    return wfd._goal_county(conn, war)


def _today(conn):
    row = we._one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def _session(conn, state=None):
    st = state if state is not None else we._load_state(conn)
    return st.get("leaguer") or None


def _save_session(conn, sess, state=None):
    st = state if state is not None else we._load_state(conn)
    st["leaguer"] = sess
    we._save_state(conn, st)


def _journal(conn, text, dedup):
    pid, _t = we._player_and_titles(conn)
    if pid:
        we._journal(conn, pid, text, dedup)


def _set_det(conn, war, det):
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war["id"], "d": json.dumps(det)})
    clear_besieged_cache()


def _can_sortie_now(conn, war, sg):
    can_sortie = bool(sg.get("can_sortie", True))
    if conn is not None and sg.get("player"):
        try:
            from db import captain as _cap
            can_sortie = _cap.can_sortie(
                conn,
                title_id=sg.get("target_title") or war.get("goal_title"),
                fort_id=sg.get("target_loc"),
            )
        except Exception:
            pass
    return can_sortie


def _atk_banners(conn, war):
    if conn is None or not war or not war.get("id"):
        return 0
    try:
        ha = (we._hosts_of(conn, war["id"]) or {}).get("attacker")
        return int(ha.get("banners") or 0) if ha else 0
    except Exception:
        return 0


def _prog_now(war, sg, today, conn=None):
    return we.siege_progress_at(
        war["id"], int(sg["invest_day"]), today,
        int(sg.get("garrison") or 0), int(sg.get("setback") or 0),
        pace=float(sg.get("pace") or 1.0),
        can_sortie=_can_sortie_now(conn, war, sg),
        wall_level=int(sg.get("wall_level") or 0), atk_banners=_atk_banners(conn, war),
        moat=bool(sg.get("moat")), learn_bonus=float(sg.get("learn_bonus") or 0.0), intr_bonus=float(sg.get("intr_bonus") or 0.0))


def _ration_rung(sg, today):
    if sg.get("days_left") is not None:
        dl, tier = int(sg["days_left"]), str(sg.get("ration_tier") or "full")
        if dl <= 5 or tier == "scraping":
            return 2
        return 1 if (dl <= 15 or tier == "half") else 0
    supply = max(1, int(sg.get("supply") or 1))
    used = (today - int(sg["invest_day"])) / supply
    return 0 if used < 1.0 / 3.0 else (1 if used < 2.0 / 3.0 else 2)


# ---------------------------------------------------------------------------
# Lockdown gates — HTTP-layer reads (never the daily replay path)
# ---------------------------------------------------------------------------

def gates_barred(conn):
    """True while the player's own county lies invested and unfallen AND
    he is inside it — travel and the post do not run for him."""
    try:
        war, det, sg = _player_siege(conn)
        if not war or not sg or sg.get("fallen_day"):
            return False
        county = _siege_county(conn, war, sg)
        return bool(county) and wfd._player_county(conn) == county
    except Exception:
        return False


def travel_refused(conn):
    return gates_barred(conn)


def besieged_county(conn):
    """The county id under an invested, unfallen player siege — or None.
    A PLACE property, not a player one: the post stops at those walls
    whoever is standing where."""
    try:
        war, det, sg = _player_siege(conn)
        if not war or not sg or sg.get("fallen_day"):
            return None
        return _siege_county(conn, war, sg)
    except Exception:
        return None


_BESIEGED_CACHE = {"sig": None, "sieges": (), "st": None, "by_node": {}}


def clear_besieged_cache():
    """Drop the per-day besieged_at memo (call on siege mutations or day roll)."""
    _BESIEGED_CACHE.update({"sig": None, "sieges": (), "st": None, "by_node": {}})


def _siege_food_info(sg, d):
    if sg.get("days_left") is not None: dl = max(0, int(sg["days_left"]))
    elif sg.get("supply") is not None: dl = max(0, int(sg.get("invest_day") or d) + int(sg.get("supply") or 0) - d)
    else: dl = 1
    tier = str(sg.get("ration_tier") or ("full", "half", "scraping")[_ration_rung(sg, d)])
    return tier, dl, (dl <= 0)


def besieged_at(conn, node, day_ord=None):
    """Live siege enclosing `node`, or None -> {war, sg, fort, stage, ration_tier, days_left, larder_empty}."""
    if not node or conn is None: return None
    try:
        d, k = (int(day_ord) if day_ord is not None else _today(conn)), str(node)
        if getattr(_live_sieges, "__module__", "") != __name__:
            st, sieges, cache = we._load_state(conn), _live_sieges(conn), None
        else:
            raging = we._rows(conn, "MATCH (w:WarNode) WHERE w.status = 'raging' RETURN w.id, w.detail ORDER BY w.id")
            if not raging or not any('"siege"' in str(r[1] or "") for r in raging):
                clear_besieged_cache()
                return None
            st = we._load_state(conn)
            sig = (id(conn), d, ward_of(conn, st), tuple((r[0], r[1]) for r in raging))
            if _BESIEGED_CACHE["sig"] != sig:
                _BESIEGED_CACHE.update({"sig": sig, "sieges": _live_sieges(conn), "st": st, "by_node": {}})
            cache = _BESIEGED_CACHE["by_node"]
            if k in cache: return dict(cache[k]) if cache[k] is not None else None
            sieges, st = _BESIEGED_CACHE["sieges"], _BESIEGED_CACHE["st"]
        for war, _det_, sg, fort in sieges:
            if in_enclosure(conn, war, sg, k, st):
                tier, dl, empty = _siege_food_info(sg, d)
                hit = {"war": war, "sg": sg, "fort": fort, "stage": siege_stage(sg),
                       "ration_tier": tier, "days_left": dl, "larder_empty": empty}
                if cache is not None: cache[k] = hit
                return dict(hit)
        if cache is not None: cache[k] = None
    except Exception:
        pass
    return None


def place_locked(conn, place_id):
    """Does this place lie inside any live besieged enclosure?"""
    return bool(place_id) and (besieged_at(conn, place_id) is not None)


# The sally port (PLAN_SALLY S1a): who is inside a besieged fort's walls and what leaving costs. HTTP-layer reads only.

SALLY_BASE, SALLY_DARK = 0.30, 0.10
SALLY_MIN, SALLY_MAX = 0.05, 0.90
SALLY_BANDS = ((0.25, "slight", "The watch on the lines is thin here; a man might slip by."),
               (0.50, "real", "There are eyes on the lines, and the road out is not unwatched."),
               (0.72, "heavy", "The lines are close and well watched; it would take luck."),
               (9.0, "grave", "The ring is tight about the walls. Few come through it unseen."))
_TOWN_TYPES = ("Settlement", "Village")


def siege_fort(conn, sg, war):
    """The besieged fort's id, only when it is a Fortification (old sieges lack target_loc; _county_fort may give a
    County): else None - a fortless siege has no walls."""
    try:
        loc = (sg or {}).get("target_loc") or we._county_fort(
            conn, (sg or {}).get("target_title") or (war or {}).get("goal_title") or "")
        if not loc:
            return None
        row = we._one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.type", {"i": loc})
        return loc if row and row[0] == "Fortification" else None
    except Exception:
        return None


def siege_stage(sg):
    return "town" if (sg or {}).get("stage") == "town" and (sg or {}).get("town_loc") else "castle"


def _live_sieges(conn):
    """[(war, det, sg, fort)]: raging, invested, unfallen sieges of a Fortification."""
    out = []
    for w in we.active_wars(conn):
        if w.get("status") != "raging":
            continue
        det = we._det(w["detail"])
        sg = det.get("siege") or {}
        if not sg.get("invest_day") or sg.get("fallen_day"):
            continue
        fort = siege_fort(conn, sg, w)
        if fort:
            out.append((w, det, sg, fort))
    return out


def siege_side(conn, war, det, sg, fort):
    """'defender' | 'attacker' | 'guest' against THIS siege (a sworn count's castle in his king's war, a rebel's
    castle besieged by his liege: his own, defender)."""
    pid, titles = we._player_and_titles(conn)
    bel = we._player_belligerent(conn, war)
    if bel == "attacker":
        return "attacker"
    own = False
    try:
        from db import knights
        own = knights.is_player_fort(conn, fort) or any(we._county_fort(conn, t) == fort for t in (titles or []))
    except Exception:
        pass
    if own or (sg.get("target_title") or war.get("goal_title")) in set(titles or []):
        return "defender"
    side = bel or we._player_ally_side(conn, war)
    sm = det.get("summons") or {}
    if not side and sm.get("answer") in ("answer_call", "send_banners"):
        side = sm.get("side") or None
    return side if side in ("attacker", "defender") else "guest"


def ward_of(conn, st=None):
    """The fort the ward latch names (he crossed from its keep onto the town node), or ''."""
    return str((st if st is not None else we._load_state(conn)).get("ward") or "")


def _bailey_node(conn, fort):
    """The town node a castle is embedded in (rule-2: generate_on_demand.castle_link), else None. A lone castle, or a
    joined/citadel castle that is not embedded, has NO bailey node: its town is a separate place."""
    try:
        from db import generate_on_demand as god
        link = god.castle_link(conn, fort)
        return link["town_id"] if link else None
    except Exception:
        return None


def in_enclosure(conn, war, sg, node, st=None):
    """Inside the walls: the fort's subtree; at the town stage the town's whole subtree; at the castle stage of a
    town castle the town NODE only while the ward latch names the fort (the bailey)."""
    fort = siege_fort(conn, sg, war)
    if not fort or not node:
        return False
    anc = _ancestry(conn, node)
    if fort in anc:
        return True
    if siege_stage(sg) == "town":
        return sg["town_loc"] in anc
    return ward_of(conn, st) == fort and bool(node) and node == _bailey_node(conn, fort)


def siege_exit(conn, src, dst):
    """None when src is outside every enclosure or dst inside it (keep -> bailey counts: the town node IS the
    bailey); else {war_id, fort, side, stage, why}. An attacker never rolls. dst None = by sea or road."""
    try:
        st = we._load_state(conn)
        for war, det, sg, fort in _live_sieges(conn):
            if not in_enclosure(conn, war, sg, src, st):
                continue
            side = siege_side(conn, war, det, sg, fort)
            if side == "attacker":
                continue
            if dst and (in_enclosure(conn, war, sg, dst, st) or (
                    siege_stage(sg) == "castle" and fort in _ancestry(conn, src) and dst == _bailey_node(conn, fort))):
                continue
            return {"war_id": war["id"], "fort": fort, "side": side,
                    "stage": siege_stage(sg), "why": "sally"}
    except Exception as exc:
        print(f"[leaguer] siege exit read skipped: {exc}")
    return None


def party_heads(party=None, carried=0):
    """Every head through the door: him, companions, knights, guards, and what is carried or led."""
    return 1 + sum(len((party or {}).get(k) or []) for k in ("companions", "knights", "guards")) + int(carried or 0)


def _searcher(conn, war):
    """The besieger's commander, else his marshal, else the ruler."""
    try:
        host = we._hosts_of(conn, war["id"]).get("attacker") or {}
        cmd = we._battle_commander(conn, host) if host else ""
        if cmd:
            return cmd
        from db import dungeon
        ruler = dungeon.ruler_of_title(conn, war["attacker_title"]) or ""
        return (dungeon._officer(conn, ruler, "marshal") or ruler) if ruler else ""
    except Exception:
        return ""


def sally_odds(conn, war, heads=1, dark=None, escaper_cid=None):
    """P(caught), SERVER ONLY. 0.30 + searcher martial/100 - escaper intrigue/100, less 0.10 in the dark (is_dark), then
    1 - (1 - p1) ** sqrt(heads), clamped [0.05, 0.90]. escaper_cid=None uses the player (unchanged)."""
    from db import dungeon
    if escaper_cid is None:
        pid, _t = we._player_and_titles(conn)
        escaper_cid = pid or ""
    if dark is None:
        import world_clock
        row = we._one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
        dark = bool(row and row[0] and world_clock.is_dark(row[0], row[1] or 0))
    s = _searcher(conn, war)
    p1 = SALLY_BASE + (dungeon._skill(conn, s, "martial") / 100.0 if s else 0.0) \
        - dungeon._skill(conn, str(escaper_cid or ""), "intrigue") / 100.0 - (SALLY_DARK if dark else 0.0)
    p1 = max(SALLY_MIN, min(0.95, p1))   # a positive floor: heads must always raise the odds
    return max(SALLY_MIN, min(SALLY_MAX, 1.0 - (1.0 - p1) ** (max(1, int(heads)) ** 0.5)))


def sally_band(p):
    """(band word, prose line): the only form that leaves the server."""
    for hi, word, line in SALLY_BANDS:
        if p < hi:
            return word, line
    return SALLY_BANDS[-1][1:]


def _chain(conn, node):
    """`node` and its containers, leaf first (8 deep)."""
    out = []
    for _ in range(8):
        if not node or node in out:
            break
        out.append(node)
        row = we._one(conn, "MATCH (a:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $b}) "
                            "RETURN a.id ORDER BY a.id LIMIT 1", {"b": node})
        node = row[0] if row else None
    return out


def outside_place(conn, fort):
    """Nearest Settlement/Village by x/y in the fort's county, else in the realm; never inside an enclosure, the
    fort's town or a held town; never a County node. None when none."""
    try:
        sieges = _live_sieges(conn)
        occupied = {t for w in we.active_wars(conn) if w.get("status") == "raging"
                    for t in (we._det(w["detail"]).get("occupied_settlements") or {})}
        from db import manpower
        held = {manpower.county_of_title(conn, r[0]) for r in we._rows(
            conn, "MATCH (g:TitleNode)-[:OCCUPIED_BY]->(:TitleNode) RETURN DISTINCT g.id")} - {None}   # enemy-held counties
        towns = {sg.get("town_loc") for _w, _d, sg, _f in sieges if sg.get("town_loc")}
        seat = _bailey_node(conn, fort)
        if seat:
            towns.add(seat)
        st = we._load_state(conn)
        chain = _chain(conn, fort)
        county = next((n for n in chain[1:] if (we._one(
            conn, "MATCH (n:LocationNode {id: $i}) RETURN n.type", {"i": n}) or [None])[0] == "County"), None)
        top = chain[-1] if len(chain) > 1 else None
        here = we._one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.x, n.y", {"i": fort})
        fx, fy = (float(here[0] or 0), float(here[1] or 0)) if here else (0.0, 0.0)
        cands = sorted(((float(r[1] or 0) - fx) ** 2 + (float(r[2] or 0) - fy) ** 2, r[0]) for r in we._rows(
            conn, "MATCH (n:LocationNode) WHERE n.type IN ['Settlement', 'Village'] RETURN n.id, n.x, n.y"))
        fallback = None
        for _d, cid in cands:
            if cid in occupied or cid in towns:
                continue
            anc = _ancestry(conn, cid)
            if fort in anc or not ((county and county in anc) or (fallback is None and top and top in anc)):
                continue
            if held & anc:
                continue   # a county the enemy holds is no free ground
            # (water between the fort and a realm-fallback place is not checked: the fort's own county, whose
            # roads reach it, is always tried first; only then the nearest free place of the realm)
            if any(in_enclosure(conn, w, sg, cid, st) for w, _d2, sg, _f in sieges):
                continue
            if county and county in anc:
                return cid
            fallback = cid
        return fallback
    except Exception as exc:
        print(f"[leaguer] outside place read skipped: {exc}")
        return None


def sally_view(conn, war, fort, heads=1):
    """{band, line, fort_name, out_to, out_to_name}: a band, never a number."""
    word, line = sally_band(sally_odds(conn, war, heads))
    row = we._one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.name", {"i": fort})
    out_to = outside_place(conn, fort)
    # (S3b) the place's name, for the card's "for <name>" when the caller does not know where the back way goes
    out_row = we._one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.name", {"i": out_to}) if out_to else None
    return {"band": word, "line": line, "fort_name": (row[0] if row else "") or "",
            "out_to": out_to, "out_to_name": (out_row[0] if out_row else "") or ""}


def sally_tried(conn, war_id, day, st=None, cid=None):
    """Did a roll turn him (or `cid`) back today?"""
    tried = (st if st is not None else we._load_state(conn)).get("sally_tried") or {}
    val = tried.get(f"{war_id}|{cid}" if cid else str(war_id))
    return val is not None and int(val) == int(day)


def mark_sally_tried(conn, war_id, day, cid=None):
    st = we._load_state(conn)
    tried = {k: v for k, v in (st.get("sally_tried") or {}).items() if int(v) >= int(day)}
    tried[f"{war_id}|{cid}" if cid else str(war_id)] = int(day)
    st["sally_tried"] = tried
    we._save_state(conn, st)


SALLY_CAUGHT_LINE = ("You slip out by the sally port and are seen. Riders run you down before you are clear of the lines, "
                     "and you are taken to the besieger's castle a captive; there will be a ransom asked.")


def _sally_teardown(conn, pid):
    """What dungeon.capture skips for the player: the open parley, his holds, his tails and leaders, the banked bars.
    Runs AFTER the captivity is begun; the shared-state work waits for the pulse's lock (a request thread may wait:
    the pulse holds it across whole LLM turns) and never skips silently: a lock that never frees is logged loudly."""
    from db.departure import teardown_player_scene
    return teardown_player_scene(conn, pid, note="the lord was taken at the lines", bank=True)


def sally_capture(conn, war, day, st):
    """A defender caught slipping out is taken captive by the besieger and placed at his fort. -> {line, captive,
    fort} or None = turned back (no captor fort, a self-capture, or already a captive); nothing is touched then.
    Order: dungeon.capture writes PRISONER_OF, tears down open parley/holds, then places into BOTH stores."""
    pid, titles = we._player_and_titles(conn)
    top = (war or {}).get("attacker_title") or ""
    try:
        from db import dungeon, knights
        cand = we._county_fort(conn, top) if top else None
        row = we._one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.type", {"i": cand or ""})
        cfort = cand if row and row[0] == "Fortification" else None
        if not (pid and top and cfort) or st.get("captivity") or dungeon.edge_of(conn, pid) or top in set(titles or []) \
                or dungeon.ruler_of_title(conn, top) == pid or knights.is_player_fort(conn, cfort):
            return None
        wfd._captivity_begin(conn, war, day, st, captor=top, line=SALLY_CAUGHT_LINE,
                             teardown_note="the lord was taken at the lines")
        st["ward"] = ""   # the latch dies with the freedom of the walls; the caller's save carries it
        we._save_state(conn, st)
    except Exception as exc:
        print(f"[leaguer] sally capture skipped: {exc}")
        return None
    return {"line": SALLY_CAUGHT_LINE, "captive": True, "fort": cfort}


def in_walls(conn):
    """gates_barred AND he stands in the enclosure (no ladders for a lord in a village inn); a fortless siege = gates_barred."""
    if not gates_barred(conn):
        return False
    try:
        war, _det_, sg = _player_siege(conn)
        if not siege_fort(conn, sg, war):
            return True
        row = we._one(conn, "MATCH (p:Character)-[:LOCATED_IN]->(n:LocationNode) WHERE 'Player' IN p.roles "
                            "RETURN n.id ORDER BY n.id LIMIT 1")
        return bool(row) and in_enclosure(conn, war, sg, row[0])
    except Exception:
        return True


WALK_TOWN_TAKEN_LINE = "The castle's town gate is barred and manned: the town below is in the enemy's hands."
WALK_CASTLE_SHUT_LINE = "The castle gate stays shut against you; its garrison holds the walls."
WALK_TOWN_SHUT_LINE = "The town gates are shut and manned against you while your leaguer stands."
WALK_HAMLET_TAKEN_LINE = "The castle gate is barred and manned: the hamlet outside lies in the enemy's lines."
def hamlet_barred(conn, src, dst):
    sieges = _live_sieges(conn) if src and dst and src != dst else ()
    if not sieges: return None
    import uuid as _u_wl
    a_src, a_dst = _ancestry(conn, src), _ancestry(conn, dst)
    for war, det, sg, fort in sieges:
        ham = "loc_" + str(_u_wl.uuid5(_u_wl.NAMESPACE_URL, f"sovereign:hamlet:{fort}"))
        sc, dc, sh, dh = fort in a_src, fort in a_dst, ham in a_src, ham in a_dst
        if sh and not sc and dc: return WALK_CASTLE_SHUT_LINE
        if sc and dh and not dc and siege_side(conn, war, det, sg, fort) != "attacker": return WALK_HAMLET_TAKEN_LINE
    return None


def _ancestry(conn, node):
    """`node` and every place that CONTAINS it (8 deep), for the walk gate."""
    return set(_chain(conn, node))


def walk_refused(conn, src, dst):
    """P11b (R12): the short walk between a besieged castle and its own town, refused - the reason as a fixed
    line, else None. While the town is occupied by the besieger (and the castle not yet taken), its town gate is
    barred: no walk either way for the defender's side or anyone else inside, and the besieger does not walk up
    into the castle. During the town stage the town and the castle are one defended enclosure (the castle
    garrison helps hold the town wall), so the defender walks between them freely; only the besieger's side is
    shut out of both. HTTP layer only (presence), never the replay."""
    if not src or not dst or src == dst:
        return None
    try:
        return _walk_refused(conn, src, dst)
    except Exception as exc:
        print(f"[leaguer] walk gate read skipped: {exc}")
        return None


def walk_gate(conn, src, dst):
    """walk_refused with a rule-2 bailey read as its castle's (the town node IS the bailey): out of the latched bailey
    walks from the castle; keep -> its own bailey is a move inside one enclosure (never the TAKEN line)."""
    try:
        if not any(w.get("status") == "raging" for w in we.active_wars(conn)):
            return None     # no war, no gate: not a read more than walk_refused's own
        wd = ward_of(conn)
        if wd and src and src == _bailey_node(conn, wd):
            src = wd
        if src and dst:
            from db import generate_on_demand as god
            lk = god.castle_link(conn, dst)
            if lk and lk["town_id"] == str(dst) and lk["fort_id"] in _ancestry(conn, src):
                dst = lk["fort_id"]
    except Exception as exc:
        print(f"[leaguer] bailey read skipped: {exc}")
    return walk_refused(conn, src, dst)


def _walk_refused(conn, src, dst):
    pairs = []
    for w in we.active_wars(conn):
        if w.get("status") != "raging":
            continue
        det = we._det(w["detail"])
        sg = det.get("siege") or {}
        for town, occ in sorted((det.get("occupied_settlements") or {}).items()):
            fort = (occ or {}).get("fort") or ""
            if town and fort and not (sg.get("fallen_day") and sg.get("target_loc") == fort):
                pairs.append((w, fort, town, "taken"))     # the castle above it still holds out
        if not sg.get("fallen_day") and sg.get("invest_day") and sg.get("stage") == "town" and sg.get("town_loc") and sg.get("target_loc"):
            pairs.append((w, sg["target_loc"], sg["town_loc"], "town_stage"))
    if not pairs:
        return hamlet_barred(conn, src, dst)
    a_src, a_dst = _ancestry(conn, src), _ancestry(conn, dst)
    for w, fort, town, why in pairs:
        src_c, dst_c = fort in a_src, fort in a_dst
        src_t = town in a_src and not src_c
        dst_t = town in a_dst and not dst_c
        if not ((src_c and dst_t) or (src_t and dst_c)):
            continue
        side = we._player_belligerent(conn, w) or we._player_ally_side(conn, w)
        if why == "taken":
            if side != "attacker":
                return WALK_TOWN_TAKEN_LINE
            if dst_c:
                return WALK_CASTLE_SHUT_LINE
        elif side == "attacker":
            return WALK_CASTLE_SHUT_LINE if dst_c else WALK_TOWN_SHUT_LINE
    return hamlet_barred(conn, src, dst)


# ---------------------------------------------------------------------------
# The live arm hook — finalize yesterday's scene, then arm today's
# escalade when the ledger's own appetite says the ladders come and the
# lord is home to meet them. Mirrors war_field.arm_battle exactly.
# ---------------------------------------------------------------------------

def arm_escalade(conn, today_ord, events=None):
    _ensure_gate_hook()
    _finalize_stale(conn, today_ord)
    war, det, sg = _player_siege(conn)
    if not war or not sg or sg.get("fallen_day"):
        return None
    ap = det.get("assault_pending") or {}
    if int(ap.get("day") or 0) == today_ord:
        return war["id"]   # already armed today — idempotent
    if 0 < int(ap.get("day") or 0) < today_ord:
        # An earlier day's armed storm was never played (he slept across
        # midnight): overwriting it would erase it, and the ledger's sweep
        # (war_engine._siege_pass, ap_day < day) lands it in this very pass.
        return None
    if not in_walls(conn):
        return None        # the lord is not home; the ledger fights alone
    can_s = _can_sortie_now(conn, war, sg)
    prog = we.siege_progress_at(
        war["id"], int(sg["invest_day"]), today_ord,
        int(sg.get("garrison") or 0), int(sg.get("setback") or 0),
        pace=float(sg.get("pace") or 1.0), can_sortie=can_s,
        wall_level=int(sg.get("wall_level") or 0), atk_banners=_atk_banners(conn, war),
        moat=bool(sg.get("moat")), learn_bonus=float(sg.get("learn_bonus") or 0.0), intr_bonus=float(sg.get("intr_bonus") or 0.0))
    dl = sg.get("days_left")
    empty = (int(dl) <= 0) if dl is not None else (today_ord >= int(sg["invest_day"]) + int(sg.get("supply") or 0))
    def_m = float(sg.get("def_morale", 75.0))
    if def_m <= 0.0 or (empty and def_m <= 25.0):
        return None        # today falls by hunger/morale collapse, not ladders
    if not we._assault_wants(war, sg, today_ord, prog):
        return None
    if sg.get("player"):
        sg["can_sortie"] = can_s
        det["siege"] = sg
    det["assault_pending"] = {"day": today_ord}
    _set_det(conn, war, det)
    line = "Ladders in the grey light. The walls will need every hand."
    _journal(conn, line, f"escalade_armed_{war['id']}_{today_ord}")
    if events is not None:
        events.append(line)
    return war["id"]


def _finalize_stale(conn, today_ord):
    """A leaguer scene left open past its day closes quietly; the ledger's
    sweep (war_engine._siege_pass) lands any unplayed escalade itself."""
    st = we._load_state(conn)
    sess = st.get("leaguer") or None
    if not sess or sess.get("done"):
        return
    if int(sess.get("day") or 0) >= today_ord:
        return
    if sess.get("phase") == "esc_final":
        # C8 r3: the wall is ALREADY down and the lord's capture waits on his answer at the hall doors
        # (_act_final_stand); midnight must not close the scene unanswered. (A stale esc_station - the
        # storm unresolved - still closes: the ledger's sweep lands it.)
        return
    sess["done"] = True
    _save_session(conn, sess, state=st)


def _scene_open(sess, today):
    """A leaguer scene the lord can still answer: today's, or the undone hall-doors scene of an earlier day."""
    return bool(sess) and not sess.get("done") and (
        int(sess.get("day") or 0) == today or sess.get("phase") == "esc_final")


# ---------------------------------------------------------------------------
# describe() — the GET payload (the WarBar strip's second lane).
# Same shape as war_field.describe: live/phase/banner_line/chip.
# ---------------------------------------------------------------------------

def _open_final_war(conn):
    """(war, det) of an OPEN esc_final session whose war the fall's score already
    ended: _player_siege only sees a raging war, but the lord woken at his doors
    must still be able to answer the scene (stand or lay down the sword)."""
    sess = _session(conn)
    if not sess or sess.get("done") or sess.get("phase") != "esc_final":
        return None, None
    war = _war_row(conn, sess.get("war_id") or "")
    if not war:
        return None, None
    return war, we._det(war["detail"])


OUTSIDE_WALLS_LINE = "The leaguer holds your walls; you are outside them."


def _outside_own_walls(conn, sg, war):
    """PLAN_SALLY S1e: an invested, unfallen siege of a real fort while he is NOT inside its enclosure (a village
    inn, the road): the leaguer's acts are for a lord at his walls. A storm-phase (no siege yet) or fortless one: False."""
    try:
        if not sg or sg.get("fallen_day") or not siege_fort(conn, sg, war):
            return False
        pid, _t = we._player_and_titles(conn)
        from db.schedule_model import _journey_of
        j = _journey_of(conn, pid) if pid else None
        if j and j.get("v") == 2:   # a live party journey: Kuzu LOCATED_IN still names the fort he left
            if j.get("state") != "at_stop":
                return True         # riding: on the road
            from db.journey_runtime import current_stop
            poi = current_stop(j).get("poi_id")
            return not (poi and in_enclosure(conn, war, sg, poi))
        row = we._one(conn, "MATCH (p:Character)-[:LOCATED_IN]->(n:LocationNode) WHERE 'Player' IN p.roles "
                            "RETURN n.id ORDER BY n.id LIMIT 1")
        return bool(row) and not in_enclosure(conn, war, sg, row[0])
    except Exception:
        return False


def _player_offensive_siege(conn, war_id=""):
    pid = we._player_and_titles(conn)[0]
    if not pid or wfd.captivity_state(conn): return None, None, None, None
    try:
        from db import dungeon, host_orders as _ho
        if dungeon.edge_of(conn, pid): return None, None, None, None
        p_county = _ho.lord_county(conn, pid) or wfd._player_county(conn)
    except Exception: p_county = wfd._player_county(conn)
    return next(((w, det, sg, fort) for w, det, sg, fort in _live_sieges(conn) if p_county and (not war_id or w["id"] == war_id) and siege_side(conn, w, det, sg, fort) == "attacker" and _siege_county(conn, w, sg) == p_county), (None, None, None, None))

def supply_camp_status(conn, war, ha, sg, today, econ_st=None):
    from db import econ_war as ew, host_orders as _ho, merchant_travel as mt, poi_reports as pr, sites, supply_carts as sc
    est = econ_st if isinstance(econ_st, dict) else pr._econ_ro(conn)
    if any(isinstance(c, dict) and c.get("war_id") == war["id"] for c in (est.get("supply_carts") or {}).values()): return False, "A supply train is already en route to this camp.", None
    if not est.get("seeded_day"): return False, "County granaries are not yet tallied.", None
    geo, (lmap, _), pid = ew._ensure_geo(conn, extra_locs=[(ha or {}).get("loc_id"), (sg or {}).get("target_loc")]), ew._political_maps(conn), we._player_and_titles(conn)[0]
    dfort = str((sg or {}).get("target_loc") or (ha or {}).get("loc_id") or we._county_fort(conn, war["goal_title"]) or "")
    dcid = geo["loc_to_county"].get(dfort) or (str(_ho.host_county_live(conn, ha, day_ord=today) or "") if ha else "") or _siege_county(conn, war, sg) or ""
    wt, cs, bs, cands = mt.hop_table(conn), (est.get("counties") or {}), (est.get("barns") or {}), []
    for cid in sorted(set(sc._friendly_counties(war, geo, lmap)) | set(sites.counties_held(conn, pid))):
        if not cid or cid == dcid or ew.is_cut(est, cid): continue
        sg_u, fid = float(((cs.get(cid) or {}).get("stock") or {}).get("grain_sack", 0.0) or 0.0), we._fort_in_county(conn, cid) or ""
        bg_u = float((bs.get(fid) or {}).get("grain_sack", 0.0) or 0.0) if fid else 0.0
        if sg_u >= sc.MIN_GRAIN_SACKS or bg_u >= sc.MIN_GRAIN_SACKS: cands.append((int((wt.get("hops") or {}).get(cid, {}).get(dcid) or 99), 0 if sg_u >= sc.MIN_GRAIN_SACKS else 1, cid, fid, dcid, dfort))
    return (True, "Dispatch a grain and ale supply train from your home county.", sorted(cands)[0]) if cands else (False, "Home barns and granaries hold too little grain to send a supply train.", None)

def dispatch_player_supply_cart(conn, war, ha, sg, today):
    from db import econ, econ_catalog as ec, supply_carts as sc
    with econ.ECON_LOCK:
        est = econ.load(conn)
        ok, why, cand = supply_camp_status(conn, war, ha, sg, today, econ_st=est)
        if not ok or not cand: return None, why
        is_sg = bool(ha and ha.get("state") == "besieging" and sg and sg.get("invest_day") and not sg.get("fallen_day"))
        rec = sc.dispatch_supply_cart(conn, est, war, ha, sg, today) if is_sg else None
        if rec is None:
            _h, ub, ocid, ofid, dcid, dfort = cand
            wg = round(min(40.0, max(8.0, float(max(1, int((ha or {}).get("banners") or 1)) * 7) / 25.0)), 2)
            tg, ta = (econ.take(est, ocid, "grain_sack", wg), econ.take(est, ocid, "ale_cask", sc.ALE_CASKS_TARGET)) if ub == 0 else (econ.barn_take(est, ofid, "grain_sack", wg), econ.barn_take(est, ofid, "ale_cask", sc.ALE_CASKS_TARGET))
            if ub != 0: we._sync_larder(conn, est, ofid)
            if tg <= 0.0: return None, "Home barns and granaries hold too little grain."
            fpd = int(round(tg * ec.good_food_pd("grain_sack") + ta * ec.good_food_pd("ale_cask")))
            if is_sg:
                sloc, dloc, path, rc, mins, eta = sc._build_route(conn, est, ocid, dcid, dfort, today)
                cid_k, anm = f"war_supply_cart_{war['id']}_{today}", we._strip(we._det(war.get("detail")).get("atk_name") or war["attacker_title"])
                rec = {"id": cid_k, "war_id": war["id"], "host_id": (ha or {}).get("id", ""), "attacker_title": war["attacker_title"], "defender_title": war["defender_title"], "origin_county": ocid, "dest_county": dcid, "dest_fort": dfort, "grain_sacks": tg, "ale_casks": ta, "food_pd": fpd, "depart_day": today, "eta_day": eta, "last_day": today, "route_counties": rc, "minutes_total": mins}
                est.setdefault("supply_carts", {})[cid_k] = rec
                js = [j for j in we._journeys_blob(conn) if j.get("id") != cid_k and j.get("char_id") != cid_k]
                js.append({"id": cid_k, "trip_id": cid_k, "char_id": cid_k, "kind": sc.KIND, "char_name": f"Supply cart for {anm}", "from": sloc, "to": dloc, "path": path, "minutes_done": 0, "minutes_total": mins, "public": False, "is_player": False, "cargo": {"war_id": war["id"], "good": "grain_sack", "units": tg, "ale_casks": ta, "food_pd": fpd, "origin_county": ocid, "dest_county": dcid, "owner_title": war["attacker_title"]}})
                we._save_journeys_blob(conn, js); sg["last_supply_cart_day"] = today
            else:
                if dcid: sc._give_goods(est, dcid, tg, ta)
                if ha and ha.get("id"): est.setdefault("hosts", {}).setdefault(ha["id"], {})["hungry_weeks"] = 0
                rec = {"grain_sacks": tg, "ale_casks": ta, "food_pd": fpd, "origin_county": ocid, "dest_county": dcid}
        econ.save(conn, est)
    return rec, ""

def _can_raid_carts(conn, war_id, sg, today):
    try:
        from db import poi_reports as _pr_d, supply_carts as _sc_d
        return today - int(sg.get("last_cart_raid_day") or 0) >= _sc_d.COOLDOWN_DAYS and bool(_sc_d.active_enemy_carts(conn, war_id, econ_st=_pr_d._econ_ro(conn)))
    except Exception: return False


def _has_spy_intel(conn, pid, fort):
    try:
        from db import finance_engine as fe, spy_staff as ss
        st = fe._load_state(conn) or {}
        return any(a.get("owner_pid") == pid and a.get("dest_fort") == fort and a.get("state") in ss.SPY_STATES_PRESENT for a in (st.get("spy_agents") or {}).values()) \
            or any(i.get("owner_pid") == pid and i.get("host_fort") == fort and i.get("state") == "active" for i in (st.get("informers") or {}).values())
    except Exception: return False


def _describe_offensive_camp(conn):
    w, det, sg, _f = _player_offensive_siege(conn)
    if not w: return None
    pid, today, banners = we._player_and_titles(conn)[0], _today(conn), _atk_banners(conn, w)
    prog = _prog_now(w, sg, today, conn=conn)
    pct, cd = min(100, max(0, int(round(100.0 * prog / max(1.0, float(we.SIEGE_FALL_PROGRESS)))))), int(sg.get("camp_food_pd") or 0) // max(1, banners)
    am, dm, stg = int(round(float(sg.get("atk_morale", 75.0)))), int(round(float(sg.get("def_morale", 75.0)))), siege_stage(sg)
    place = we._strip((sg.get("town_name") if stg == "town" else "") or sg.get("target_name") or det.get("goal_name") or "the walls")
    pr, ap_t, did_t = sg.get("parley_ready"), int((det.get("assault_pending") or {}).get("day") or 0) == today, int(sg.get("last_assault_day") or 0) >= today
    h_done, mpct = isinstance(pr, dict) and int(pr.get("day") or 0) == today, int(round(100.0 * we.SIEGE_ASSAULT_MIN / max(1.0, float(we.SIEGE_FALL_PROGRESS))))
    s_ok = (not ap_t) and (not did_t) and banners > 0 and (prog >= we.SIEGE_ASSAULT_MIN or we.gate_open_live(sg))
    s_why = ("The walls were already stormed today." if did_t else "Assault already ordered for today." if ap_t else "No banners stand ready to storm." if banners <= 0 else f"Siege works need {mpct}% before storming." if not s_ok else "Arm ladders and order an assault on the walls.")
    sup_ok, sup_why, _ = supply_camp_status(conn, w, (we._hosts_of(conn, w["id"]) or {}).get("attacker") or {}, sg, today)
    is_bel = we._player_belligerent(conn, w) == "attacker"
    acts = [{"id": "send_herald", "label": "Send herald", "disabled": h_done, "title": "A white-flag parley already stands ready today." if h_done else "Send a same-day white-flag herald to the walls."},
            {"id": "order_storm", "label": "Order storm", "disabled": not s_ok, "title": s_why},
            {"id": "send_supplies", "label": "Send supplies", "disabled": not sup_ok, "title": sup_why},
            {"id": "lift_siege", "label": "Lift siege", "disabled": not is_bel, "title": "Strike camp, lift the siege, and recall your host home." if is_bel else "Only the war leader may lift the siege."}]
    try:
        from db import plot_betray as pb
        if _f and not we.gate_open_live(sg):
            cands = pb.corruptible_gate_insiders(conn, _f, pid)
            if cands and (_has_spy_intel(conn, pid, _f) or (today - int(sg.get("invest_day") or today) >= 7 and (
                    int(sg.get("days_left") if sg.get("days_left") is not None else 99) <= 5
                    or any(c["op"] <= -15 or c["unpaid"] or (not c.get("placeholder") and (c["greedy"] or c["deceitful"])) for c in cands)))):
                acts.append({"id": "bribe_gate", "label": "Bribe a gatekeeper", "disabled": False, "title": "Offer silver to a corruptible insider to unbar the postern gate."})
    except Exception: pass
    return {"live": True, "mode": "offensive", "phase": "camp_siege", "war_id": w["id"], "title": f"Siege camp before {place}",
            "banner_line": f"{'Town walls' if stg == 'town' else 'Castle walls'} · Works {pct}% · Camp food {cd}d · Morale {am}/{dm}", "chip": None, "building_id": None, "camp_actions": acts}

def camp_action(conn, action, war_id="", bribe_d=400):
    act_k, pid, today = str(action or "").strip().lower(), we._player_and_titles(conn)[0], _today(conn)
    if act_k == "raid_supply_carts":
        from db import supply_carts as sc
        w_def, det_d, sg_d = _player_siege(conn)
        if not w_def or not sg_d or sg_d.get("fallen_day") or (war_id and w_def["id"] != str(war_id)):
            return {"ok": False, "reason": "No defensive siege stands for a supply raid."}
        if wfd.captivity_state(conn) or _outside_own_walls(conn, sg_d, w_def):
            return {"ok": False, "reason": "You must stand within your besieged walls to order a supply raid."}
        fort_d = siege_fort(conn, sg_d, w_def)
        if not fort_d or siege_side(conn, w_def, det_d or {}, sg_d, fort_d) != "defender":
            return {"ok": False, "reason": "Only a defender at the walls may raid enemy supply carts."}
        return sc.raid_enemy_carts(conn, w_def["id"], pid, day_ord=today)
    w, det, sg, _f = _player_offensive_siege(conn, war_id=str(war_id or ""))
    if not w: return {"ok": False, "reason": "You are not standing at an active siege camp as attacker."}
    if act_k == "bribe_gate":
        from db import plot_betray as pb
        r = pb.offer_gate_bribe(conn, pid, _f, int(bribe_d or 400), now_min=today * 1440 + 600)
        if r.get("ok"):
            _journal(conn, "Your silver found a willing hand inside the besieged walls.", f"camp_bribe_{w['id']}_{today}")
            return {"ok": True, "message": f"Your silver found a hand on the gate ({r.get('paid_d', 0)}d).", **r}
        return {"ok": False, "reason": r.get("reason") or "The gatekeeper refused your silver.", **{k: v for k, v in r.items() if k != "ok"}}
    if act_k == "send_herald":
        from db import siege_parley
        r = siege_parley.send_siege_herald(conn, pid, w["id"], "request_parley")
        return {"ok": True, "message": r.get("line") or "A white-flag herald rides to the gate.", "granted": bool(r.get("granted"))} if r.get("ok") else {"ok": False, "reason": r.get("reason") or "The herald could not reach the walls."}
    if act_k == "order_storm":
        if int(sg.get("last_assault_day") or 0) >= today: return {"ok": False, "reason": "The walls were already stormed today."}
        if int((det.get("assault_pending") or {}).get("day") or 0) == today: return {"ok": False, "reason": "Assault is already ordered for today."}
        if _atk_banners(conn, w) <= 0: return {"ok": False, "reason": "No banners stand ready to storm."}
        if _prog_now(w, sg, today, conn=conn) < we.SIEGE_ASSAULT_MIN and not we.gate_open_live(sg): return {"ok": False, "reason": "Siege works are not ready for a storm yet."}
        det["assault_pending"] = {"day": today, "by": "attacker"}; _set_det(conn, w, det); _journal(conn, "You ordered the ladders forward; the host readies to storm the walls.", f"camp_storm_{w['id']}_{today}")
        return {"ok": True, "message": "Ladders armed — the assault is ordered for the storm."}
    if act_k == "send_supplies":
        ha = (we._hosts_of(conn, w["id"]) or {}).get("attacker")
        if not ha or ha.get("state") == "disbanded": return {"ok": False, "reason": "No besieging host stands in the field."}
        rec, why = dispatch_player_supply_cart(conn, w, ha, sg, today)
        if not rec: return {"ok": False, "reason": why or "No supply train could be dispatched."}
        det["siege"] = sg; _set_det(conn, w, det); _journal(conn, "You sent word home for a grain and ale train to feed the siege camp.", f"camp_supply_{w['id']}_{today}")
        return {"ok": True, "message": f"Supply train dispatched ({rec['grain_sacks']:g} grain, {rec['ale_casks']:g} ale)."}
    if act_k == "lift_siege":
        if we._player_belligerent(conn, w) != "attacker": return {"ok": False, "reason": "Only the war leader may lift the siege."}
        from db import host_orders as _ho
        r = _ho.issue(conn, w["id"], "withdraw", force_immediate=True)
        if not r.get("ok"): return {"ok": False, "reason": r.get("reason") or "Could not recall your host."}
        we._lift_siege(conn, w, today); _journal(conn, "You struck camp before the walls and recalled your host home.", f"camp_lift_{w['id']}_{today}")
        return {"ok": True, "message": "The siege is lifted and your host is ordered home."}
    return {"ok": False, "reason": f"Unknown siege camp action '{act_k}'."}


def describe(conn):
    _ensure_gate_hook()   # a resumed gate fight needs its end hook armed
    war, det, sg = _player_siege(conn)
    if war and wfd.captivity_state(conn):
        war = None    # a captive holds no walls: no siege actions are offered
    if not war:
        war, det = _open_final_war(conn)
    if not war:
        if (off := _describe_offensive_camp(conn)) is not None: return off
        return {"live": False, "phase": "none", "war_id": "", "title": "",
                "banner_line": "", "chip": None, "building_id": None,
                "reason": "no leaguer stands at your walls"}
    today = _today(conn)
    det = det or {}
    title = "Your own walls"

    sess = _session(conn)
    if _outside_own_walls(conn, sg, war):       # presence BEFORE the open scene: no chip, nothing to resume
        return {"live": True, "mode": "defensive", "phase": "leaguer", "war_id": war["id"], "title": title,
                "banner_line": OUTSIDE_WALLS_LINE, "chip": None, "building_id": None}
    if _scene_open(sess, today):
        return {"live": True, "mode": "defensive", "phase": sess.get("phase") or "leaguer",
                "war_id": war["id"], "title": title,
                "banner_line": "The day is not done with you.",
                "chip": {"id": "resume", "label": "Back to it"},
                "building_id": None}

    if sg and not sg.get("fallen_day"):
        ap = det.get("assault_pending") or {}
        if int(ap.get("day") or 0) == today:
            return {"live": True, "mode": "defensive", "phase": "escalade_dawn",
                    "war_id": war["id"], "title": title,
                    "banner_line": "LADDERS — they are coming over "
                                   "the wall today.",
                    "chip": {"id": "man_the_walls",
                             "label": "Man the walls"},
                    "building_id": None}
        day_n = today - int(sg["invest_day"])
        rung = _ration_rung(sg, today)
        hint = ("the larder holds", "short commons",
                "the larder scrapes")[rung]
        d_acts = ([{"id": "raid_supply_carts", "label": "Raid supply carts", "disabled": False,
                    "title": "Ambush an enemy siege supply train on the road."}]
                  if _can_raid_carts(conn, war["id"], sg, today) else [])
        return {"live": True, "mode": "defensive", "phase": "leaguer", "war_id": war["id"],
                "title": title, "banner_line": f"The leaguer holds your walls — {_day_word(day_n)} day, and {hint}.",
                "chip": {"id": "open", "label": "See to the walls"}, "building_id": None, **({"camp_actions": d_acts} if d_acts else {})}

    if not sg:
        hosts = we._hosts_of(conn, war["id"])
        ha = hosts.get("attacker")
        if ha and ha.get("state") in ("camped", "marching", "besieging") \
                and int(ha.get("banners") or 0) > 0:
            return {"live": True, "mode": "defensive", "phase": "storm", "war_id": war["id"],
                    "title": title,
                    "banner_line": "A host is on the road for YOUR "
                                   "walls.",
                    "chip": {"id": "open", "label": "See to the walls"},
                    "building_id": None}

    if (off := _describe_offensive_camp(conn)) is not None: return off
    return {"live": False, "phase": "none", "war_id": war["id"],
            "title": title, "banner_line": "", "chip": None,
            "building_id": None, "reason": "the walls keep their own"}


_DAY_WORDS = ("first", "second", "third", "fourth", "fifth", "sixth",
              "seventh", "eighth", "ninth", "tenth", "eleventh",
              "twelfth", "thirteenth", "fourteenth", "fifteenth",
              "sixteenth", "seventeenth", "eighteenth", "nineteenth",
              "twentieth")


def _day_word(n):
    n = max(1, int(n))
    return _DAY_WORDS[n - 1] if n <= len(_DAY_WORDS) else "long"


# ---------------------------------------------------------------------------
# act() — the POST state machine. Most acts are stateless one-shots that
# record facts; only the escalade carries a session cursor.
# ---------------------------------------------------------------------------

def _deflect(reason):
    return {"ok": False, "reason": reason,
            "line": "The walls have their own clock; that moment is "
                    "gone from it."}


def _scene(phase, title, narration, chips, speech=None, done=False,
           reenter=False):
    out = {"phase": phase, "title": title,
           "narration": narration if isinstance(narration, list)
           else [narration],
           "chips": chips, "done": done}
    if speech:
        out["speech"] = speech
    if reenter:
        out["reenter"] = True
    return out


def _chips(*pairs):
    return [{"id": i, "label": l} for i, l in pairs if i]


def act(conn, action, words=None):
    war, det, sg = _player_siege(conn)
    if wfd.captivity_state(conn):
        return _deflect("you are a captive; the walls are not yours to hold")
    today = _today(conn)
    if not war and action in ("stand_at_the_doors", "lay_down_sword", "resume"):
        war, det = _open_final_war(conn)      # the fall ended the war; the doors still wait for his answer
    if not war:
        return _deflect("no war stands at your walls")
    st = we._load_state(conn)
    sess = st.get("leaguer") or None

    if _outside_own_walls(conn, sg, war):       # presence BEFORE the open scene; every act deflects
        return _deflect(OUTSIDE_WALLS_LINE)

    if action == "resume" and _scene_open(sess, today):
        return {"ok": True, "scene": _scene_for(conn, war, det, sg, sess)}

    if action == "open":
        return _act_open(conn, war, det, sg, today)
    if action in ("prep_provisions", "prep_levy_in", "prep_relief"):
        return _act_prep(conn, war, det, sg, today, action)
    if action == "walls_parley":
        return _act_parley(conn, war, det, sg, today)
    if action in ("ask_terms", "yield_the_keys"):
        return _act_ask_terms(conn, war, det, sg, today)
    if action == "confirm_yield":
        return _act_yield(conn, war, det, sg, today)
    if action == "defy":
        return _act_defy(conn, war, det, sg, today)
    if action == "sortie":
        return _act_sortie(conn, war, det, sg, today)
    if action == "raid_supply_carts":
        from db import supply_carts as sc
        pid, _t = we._player_and_titles(conn)
        r = sc.raid_enemy_carts(conn, war["id"], pid, day_ord=today)
        if not r.get("ok"): return _deflect(r.get("reason") or "no supply train is within reach")
        return {"ok": True, "scene": _scene("leaguer", "The road", [r["message"]], _chips(("open", "Back to the walls")))}
    if action == "defiant_feast":
        return _act_feast(conn, war, det, sg, today)
    if action == "set_ration" or action in ("ration_full", "ration_half", "ration_scraping"):
        tier = (words if action == "set_ration" else action.split("_", 1)[1])
        return _act_set_ration(conn, war, det, sg, today, tier)
    if action in ("open_castle_barn", "requisition_town_grain"):
        return _act_town_dilemma(conn, war, det, sg, today, action)
    if action == "send_word_by_postern":
        return _act_postern(conn, war, det, sg, today)
    if action == "man_the_walls":
        return _act_escalade_open(conn, st, war, det, sg, today)
    if action in ("station_walls", "station_gatehouse", "station_keep"):
        return _act_escalade_station(conn, st, sess, war, det, sg, today,
                                     action)
    if action in ("stand_at_the_doors", "lay_down_sword"):
        return _act_final_stand(conn, st, sess, war, det, sg, today, action)
    if action == "see_it_out":
        return _act_escalade_close(conn, st, sess, war, det, sg, today)
    return _deflect(f"'{action}' is not before you now")


def _prep_done(det):
    return det.get("leaguer_prep") or {}


def _act_open(conn, war, det, sg, today):
    """The walls card — the day's texture and every live chip."""
    title = "Your own walls"
    if sg and not sg.get("fallen_day"):
        day_n = today - int(sg["invest_day"])
        rung = _ration_rung(sg, today)
        lines = [_pick(LEAGUER_TEXTURE, f"leaguer_tex|{war['id']}|{today}"),
                 RATION_LINES[rung]]
        prep = _prep_done(det)
        rel = prep.get("relief") or {}
        chips = []
        last_sortie = int((det.get("siege") or {})
                          .get("last_player_sortie") or 0)
        can_s = True
        try:
            from db import captain
            can_s = captain.can_sortie(conn, title_id=(sg or {}).get("target_title") or war.get("goal_title"),
                                       fort_id=(sg or {}).get("target_loc"))
        except Exception:
            can_s = True
        if can_s and today - last_sortie >= LEAGUER_SORTIE_COOLDOWN:
            chips.append(("sortie", "Send out a sortie"))
        if _can_raid_carts(conn, war["id"], sg, today):
            chips.append(("raid_supply_carts", "Raid enemy supply carts"))
        if not (det.get("siege") or {}).get("feast_done"):
            chips.append(("defiant_feast", "Order a defiant feast"))
        cur_r = str(sg.get("ration_tier") or "full")
        for r_k, r_lbl in (("full", "Full rations"), ("half", "Half rations"), ("scraping", "Scraping rations")):
            if r_k != cur_r:
                chips.append((f"ration_{r_k}", r_lbl))
        if sg.get("stage") == "town" and today - int(sg.get("dilemma_day") or 0) >= 7:
            chips.append(("open_castle_barn", "Open castle barn to the town"))
            chips.append(("requisition_town_grain", "Requisition town grain for the keep"))
        if not rel or (rel.get("taken") and not rel.get("postern_done")):
            chips.append(("send_word_by_postern",
                          "Send word out by the postern"))
        chips.append(("walls_parley", "Speak with them from the gate"))
        chips.append(("yield_the_keys", "Give up the keys"))
        return {"ok": True, "scene": _scene(
            "leaguer", title, lines, _chips(*chips))}

    # Before the ring closes: the storm, and the preparations.
    hosts = we._hosts_of(conn, war["id"])
    ha = hosts.get("attacker") or {}
    if not ha or ha.get("state") == "disbanded":
        return _deflect("no host is on your road")
    prep = _prep_done(det)
    lines = [_pick(STORM_LINES, f"storm|{war['id']}|{today}")]
    chips = []
    if not prep.get("provisions"):
        chips.append(("prep_provisions", "Lay in provisions"))
    if not prep.get("levy_in"):
        chips.append(("prep_levy_in", "Call the levy inside"))
    if not prep.get("relief"):
        chips.append(("prep_relief", "Send a rider for relief"))
    if not chips:
        lines.append("What could be done is done. Now the waiting.")
    return {"ok": True, "scene": _scene("storm", title, lines,
                                        _chips(*chips))}


def _act_prep(conn, war, det, sg, today, action):
    if sg:
        return _deflect("the ring is closed; that time is spent")
    prep = det.get("leaguer_prep") or {}
    key = {"prep_provisions": "provisions", "prep_levy_in": "levy_in",
           "prep_relief": "relief"}[action]
    if prep.get(key):
        return _deflect("it is already done")
    pid, _t = we._player_and_titles(conn)

    if key == "provisions":
        from db import econ as _econ
        econ_st = _econ.load(conn)
        if econ_st.get("seeded_day"):
            res = we._apply_prep_provisions(
                conn, war["id"], econ_st=econ_st, save_econ=True,
                pid=pid, require_prep_flag=False,
            )
            if not res or not res.get("ok"):
                return {
                    "ok": False,
                    "reason": (res or {}).get("reason") or "no coin",
                    "line": (res or {}).get("line")
                    or "Neither the chest nor your purse can fill "
                       "the cellars. The geese stay sold.",
                }
        else:
            # The county chest pays; the lord's own purse covers a poor chest. The geese and
            # grain are the county's: the price reaches the Count title that holds its store
            # (nobody, and no debit, when the store is his own).
            paid = we.provisions_pay(conn, war["goal_title"], pid, we.PROVISIONS_COST,
                                     key=f"prov|{war['id']}")
            if not paid:
                return {"ok": False, "reason": "no coin",
                        "line": "Neither the chest nor your purse can fill "
                                "the cellars. The geese stay sold."}
        prep[key] = {"day": today}
    elif key == "levy_in":
        prep[key] = {"day": today}
    else:   # relief — the road is still open enough for one keyed rider
        taken = we.h01(f"relief_rider|{war['id']}|{today}") \
            < we.RELIEF_RIDER_TAKEN_P
        prep[key] = {"day": today, "taken": bool(taken)}
        if taken:
            # He learns of it as matured news, days later — not tonight.
            we._mint_event(conn, war, "war_rider_taken", today,
                           "A man of the county was taken on the road "
                           "with a letter sewn in his coat.")
    det["leaguer_prep"] = prep
    _set_det(conn, war, det)
    _journal(conn, PREP_LINES[key], f"leaguer_prep_{key}_{war['id']}")
    # The prep card stands on its own — war declared is reason enough to
    # fill the cellars, whether or not their host has marched yet.
    chips = []
    if not prep.get("provisions"):
        chips.append(("prep_provisions", "Lay in provisions"))
    if not prep.get("levy_in"):
        chips.append(("prep_levy_in", "Call the levy inside"))
    if not prep.get("relief"):
        chips.append(("prep_relief", "Send a rider for relief"))
    return {"ok": True, "scene": _scene(
        "storm", "Your own walls", [PREP_LINES[key]], _chips(*chips))}


def _act_parley(conn, war, det, sg, today):
    if not sg or sg.get("fallen_day"):
        return _deflect("there is no one at your gate to speak with")
    prog = _prog_now(war, sg, today, conn=conn)
    frac = prog / float(we.SIEGE_FALL_PROGRESS)
    rung = 0 if frac < PARLEY_RUNGS[0] else (1 if frac < PARLEY_RUNGS[1]
                                             else 2)
    atk = we._strip((det or {}).get("atk_name", "the enemy"))
    return {"ok": True, "scene": _scene(
        "parley", "The gatehouse",
        ["You take the gatehouse walk with the marshal and look down "
         "at their herald under his white rag."],
        _chips(("defy", "Defy them"),
               ("ask_terms", "Ask for the terms in writing")),
        speech=[{"name": f"The herald of {atk}",
                 "text": PARLEY_DEMANDS[rung]}])}


def _act_ask_terms(conn, war, det, sg, today):
    if war.get("status") != "raging" or not sg or sg.get("fallen_day"):
        return _deflect("there is no one at your gate to offer terms")
    prog = _prog_now(war, sg, today, conn=conn)
    frac = prog / float(we.SIEGE_FALL_PROGRESS)
    rung = 0 if frac < PARLEY_RUNGS[0] else (1 if frac < PARLEY_RUNGS[1]
                                             else 2)
    atk = we._strip((det or {}).get("atk_name", "the enemy"))
    _pid, ptitles = we._player_and_titles(conn)
    tset = set(ptitles or ())
    is_leader_goal = (war.get("defender_title") in tset
                      and (not sg.get("target_title")
                           or sg.get("target_title") == war.get("goal_title")))
    if is_leader_goal:
        note = ("Their clerk sets the parchment on the ditch-lip: open the "
                "gates and this war ends on their terms, your household "
                "spared.")
    elif sg.get("stage") == "town":
        note = ("Their clerk sets the parchment on the ditch-lip: open the "
                "town gates and your men fall back behind the castle wall.")
    else:
        note = ("Their clerk sets the parchment on the ditch-lip: give up "
                "these keys and this castle passes into their keeping while "
                "the war goes on elsewhere; your household is spared.")
    return {"ok": True, "scene": _scene(
        "parley_terms", "Written terms",
        [note],
        _chips(("confirm_yield", "Confirm: surrender the keys"),
               ("open", "Refuse and hold the walls")),
        speech=[{"name": f"The herald of {atk}",
                 "text": PARLEY_DEMANDS[rung]}])}


def _act_defy(conn, war, det, sg, today):
    if not sg or sg.get("fallen_day"):
        return _deflect("there is no one to defy")
    if not sg.get("defied"):
        sg["defied"] = True
        det["siege"] = sg
        _set_det(conn, war, det)
    _journal(conn, "You gave your answer from the gatehouse, and it was "
                   "short.", f"leaguer_defied_{war['id']}")
    return {"ok": True, "scene": _scene(
        "leaguer", "The gatehouse",
        [PARLEY_DEFY_LINES[0],
         "Defiance has a price: men who are laughed at build ladders "
         "faster."],
        _chips(("open", "Back to the walls")))}


def _sortie_success_p(conn, war, sg):
    wh = sg.get("wall_holder") or ""
    p = LEAGUER_SORTIE_P + min(0.2, int(sg.get("garrison") or 0) / 4000.0) + we._sortie_intrigue_bonus(conn, sg.get("target_title") or war.get("goal_title"), wh)
    try:
        from db import vampire as _vamp, vampire_sun as _vsun
        pid = we._player_and_titles(conn)[0]
        if not _vsun.sun_up(*we._clock_date_min(conn)) and any(c and _vamp.is_vampire_cid(conn, c) for c in (pid, wh)): p += 0.15
    except Exception: pass
    return min(0.95, p)


def _act_sortie(conn, war, det, sg, today):
    if not sg or sg.get("fallen_day"):
        return _deflect("the sally port opens on nothing")
    try:
        from db import captain
        if not captain.can_sortie(conn, title_id=(sg or {}).get("target_title") or war.get("goal_title"),
                                  fort_id=(sg or {}).get("target_loc")):
            return _deflect("no captain or knight stands upon the walls to lead a sortie")
    except Exception:
        pass
    last = int(sg.get("last_player_sortie") or 0)
    if today - last < LEAGUER_SORTIE_COOLDOWN:
        return _deflect("the men who went last night are still sleeping "
                        "it off")
    garrison = int(sg.get("garrison") or 0)
    p = _sortie_success_p(conn, war, sg)
    made = we.h01(f"leaguer_sortie|{war['id']}|{today}") < p
    sg["last_player_sortie"] = today
    if made:
        sg["setback"] = int(sg.get("setback") or 0) + LEAGUER_SORTIE_BITE
        sg["def_morale"] = round(min(100.0, float(sg.get("def_morale", 75.0)) + 6.0), 2)
        sg["atk_morale"] = round(max(0.0, float(sg.get("atk_morale", 75.0)) - 6.0), 2)
        line = _pick(SORTIE_WIN_LINES, f"sortie_w|{war['id']}|{today}")
        _journal(conn, "The night sortie fired their works. The men came "
                       "home over the wall, laughing in whispers.",
                 f"leaguer_sortie_{war['id']}_{today}")
    else:
        sg["garrison"] = max(0, int(garrison * (1.0 - LEAGUER_SORTIE_GARRISON_COST)))
        sg["def_morale"] = round(max(0.0, float(sg.get("def_morale", 75.0)) - 4.0), 2)
        line = _pick(SORTIE_LOSS_LINES, f"sortie_l|{war['id']}|{today}")
        _journal(conn, "The sortie went into a waking picket and paid "
                       "for it.", f"leaguer_sortie_{war['id']}_{today}")
        pid, _t = we._player_and_titles(conn)
        if pid:
            try:
                from db import affect
                affect.feel(conn, pid, stress=SORTIE_FAIL_STRESS, mood="stressed",
                            why="repulsed siege sortie", tag="leaguer")
            except Exception:
                pass
    det["siege"] = sg
    _set_det(conn, war, det)
    return {"ok": True, "scene": _scene(
        "leaguer", "Your own walls", [line],
        _chips(("open", "Back to the walls")))}


def _recalc_days_left(conn, econ_st, war, sg):
    from db import econ as _econ
    if not isinstance(econ_st, dict) or not econ_st.get("seeded_day"): return
    burn = we._siege_daily_burn(sg)[0]
    if sg.get("stage") == "town":
        cid = _siege_county(conn, war, sg)
        pd = _econ.food_pd(((econ_st.get("counties") or {}).get(cid) or {}).get("stock") or {}) if cid else 0
    else:
        fid = siege_fort(conn, sg, war)
        pd = _econ.barn_food_pd(econ_st, fid) if fid else 0
    sg["days_left"] = pd // burn if pd > 0 else 0


def _xfer_food(src, dst, want_pd):
    from db import econ_catalog as ec
    moved = 0
    for g in ec.EAT_ORDER:
        if moved >= want_pd: break
        pd_u, have = ec.good_food_pd(g), float(src.get(g, 0.0) or 0.0)
        if pd_u <= 0 or have <= 0.0: continue
        take = round(min(have, (want_pd - moved) / float(pd_u)), 2)
        if take <= 0.0: continue
        rem = round(have - take, 2)
        if rem <= 0.005: src.pop(g, None)
        else: src[g] = rem
        dst[g] = round(float(dst.get(g, 0.0) or 0.0) + take, 2)
        moved += int(round(take * pd_u))
    return moved


def _dilemma_judge(conn, pid, fort_id, town_id, shows, betrays, why):
    if not pid: return
    from db import virtues
    seen = set()
    for lid in (x for x in (fort_id, town_id) if x):
        for q in ("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $l}) WHERE coalesce(c.is_dead, false) = false RETURN c.id",
                  "MATCH (l:LocationNode {id: $l})-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id"):
            seen.update(cid for (cid,) in we._rows(conn, q, {"l": lid}) if cid and cid != pid)
    for k in sorted(seen)[:12]:
        virtues.judge(conn, k, pid, shows, betrays, 1.0, why)


def _act_set_ration(conn, war, det, sg, today, tier):
    if not sg or sg.get("fallen_day"): return _deflect("no siege stands at your walls")
    t = str(tier or "").strip().lower()
    if t not in we.RATION_BURN: return _deflect("choose full, half, or scraping rations")
    sg["ration_tier"] = t
    try:
        from db import econ as _econ
        _recalc_days_left(conn, _econ.load(conn), war, sg)
    except Exception:
        pass
    det["siege"] = sg; _set_det(conn, war, det)
    return {"ok": True, "scene": _scene("leaguer", "The larder",
            [f"The steward cuts the tally to {t} rations ({int(sg.get('days_left') or 0)} days left)."],
            _chips(("open", "Back to the walls")))}


def _act_town_dilemma(conn, war, det, sg, today, action):
    if not sg or sg.get("fallen_day") or sg.get("stage") != "town": return _deflect("the town wall is not under siege")
    if today - int(sg.get("dilemma_day") or 0) < 7: return _deflect("the granaries were already measured this week")
    from db import econ as _econ, finance_engine as fe, manpower as _mp
    fid, cid = siege_fort(conn, sg, war), _siege_county(conn, war, sg)
    ctid = (_mp.title_of_county(conn, cid) if cid else "") or (sg.get("target_title") or war.get("goal_title") or "")
    if not fid or not cid: return _deflect("there is no granary to draw from")
    with _econ.ECON_LOCK:
        econ_st = _econ.load(conn)
        if not econ_st.get("seeded_day"): return _deflect("the granaries are uncounted")
        if cid not in (econ_st.get("counties") or {}): return _deflect("there is no granary to draw from")
        barn, cstock = econ_st.setdefault("barns", {}).setdefault(fid, {}), econ_st["counties"][cid].setdefault("stock", {})
        if action == "open_castle_barn":
            if _xfer_food(barn, cstock, 7 * we._siege_daily_burn(sg)[0]) <= 0: return _deflect("the castle barn is bare")
            sg["def_morale"] = round(min(100.0, float(sg.get("def_morale", 75.0)) + 10.0), 2)
            u_delta, line = -5, "You unbar the castle barn for the town folk; bread reaches the wall and hearts lift."
            j_args = (("Compassionate", "Generous"), (), "opened the castle barn to the besieged town")
        else:
            c_burn = max(1, int(round(int(sg.get("castle_garrison") or sg.get("garrison") or 1) + 0.5 * int(sg.get("civ_mouths") or 0))))
            if _xfer_food(cstock, barn, 14 * c_burn) <= 0: return _deflect("the town granaries are bare")
            sg["def_morale"] = round(max(0.0, float(sg.get("def_morale", 75.0)) - 10.0), 2)
            u_delta, line = 10, "Your men haul the town's grain up into the keep; dark looks follow the carts."
            j_args = ((), ("Just", "Compassionate"), "requisitioned grain from the besieged town")
        sg["dilemma_day"] = today
        _econ.reprice_county(econ_st, cid)
        we._sync_larder(conn, econ_st, fid); _recalc_days_left(conn, econ_st, war, sg); _econ.save(conn, econ_st)
    pid, _t = we._player_and_titles(conn)
    _dilemma_judge(conn, pid, fid, sg.get("town_loc"), *j_args)
    if ctid:
        fst = fe._load_state(conn); u = fst.setdefault("unrest", {})
        u[ctid] = max(0, min(100, int(u.get(ctid, 0) or 0) + u_delta)); fe._save_state(conn, fst)
    det["siege"] = sg; _set_det(conn, war, det); _journal(conn, line, f"leaguer_{action}_{war['id']}_{today}")
    return {"ok": True, "scene": _scene("leaguer", "The granaries", [line], _chips(("open", "Back to the walls")))}


def _act_feast(conn, war, det, sg, today):
    if not sg or sg.get("fallen_day"): return _deflect("the hall is not in a feasting mood")
    if sg.get("feast_done"): return _deflect("the good casks are already drunk")
    from db import econ as _econ
    fid = siege_fort(conn, sg, war)
    with _econ.ECON_LOCK:
        econ_st = _econ.load(conn)
        if econ_st.get("seeded_day") and fid:
            b = (econ_st.get("barns") or {}).get(fid) or {}
            need_pd = max(1, int(round(int(sg.get("castle_garrison") or sg.get("garrison") or 1) + 0.5 * int(sg.get("civ_mouths") or 0))))
            drink = "wine_cask" if float(b.get("wine_cask", 0.0) or 0.0) >= 0.5 else ("ale_cask" if float(b.get("ale_cask", 0.0) or 0.0) >= 0.5 else "")
            if _econ.barn_food_pd(econ_st, fid) < need_pd or not drink:
                return _deflect("the larder and cellar are too dry for a defiant feast")
            _econ.barn_take(econ_st, fid, drink, 0.5); _econ.barn_eat(econ_st, fid, need_pd)
            we._sync_larder(conn, econ_st, fid); _recalc_days_left(conn, econ_st, war, sg); _econ.save(conn, econ_st)
    sg["feast_done"] = True
    sg["def_morale"] = round(min(100.0, float(sg.get("def_morale", 75.0)) + 10.0), 2)
    det["siege"] = sg; _set_det(conn, war, det)
    pid, _t = we._player_and_titles(conn)
    if fid:
        try:
            from db import drama_engine as _de_lf, finance_engine as _fe_lf
            fst = _fe_lf._load_state(conn) or {}
            fst.setdefault("active_feast", {})[fid] = {
                "day": int(today), "tier": "customary", "occasion": "defiant_siege",
                "host_cid": pid or "", "defiant": True,
            }
            _fe_lf._save_state(conn, fst)
            _de_lf.stage_hall_feast(conn, fid, pid or "", "customary", "defiant_siege",
                                    int(today), defiant=True)
        except Exception as exc:
            print(f"[leaguer] defiant hall feast skipped: {exc}")
    if pid:
        try:
            from db import affect
            affect.feel(conn, pid, stress=FEAST_STRESS, mood="jovial", why="defiant siege feast", tag="leaguer")
        except Exception:
            pass
    _journal(conn, "You ordered the good casks up while their engine knocked. Men went back to the wall singing.",
             f"leaguer_feast_{war['id']}")
    return {"ok": True, "scene": _scene("leaguer", "The hall", [FEAST_LINES[0]], _chips(("open", "Back to the walls")))}


def _act_postern(conn, war, det, sg, today):
    if not sg or sg.get("fallen_day"):
        return _deflect("the postern opens on an open road — just send "
                        "a rider")
    prep = det.get("leaguer_prep") or {}
    rel = prep.get("relief") or {}
    if rel and not rel.get("taken"):
        return _deflect("your word is already out")
    caught = we.h01(f"postern|{war['id']}|{today}") < POSTERN_CAUGHT_P
    prep["relief"] = {"day": today, "taken": bool(caught),
                      "postern_done": True}
    det["leaguer_prep"] = prep
    _set_det(conn, war, det)
    pid, _t = we._player_and_titles(conn)
    if caught:
        if pid:
            try:
                from db import affect
                affect.feel(conn, pid, stress=POSTERN_CAUGHT_STRESS, mood="stressed",
                            why="postern messenger caught", tag="leaguer")
            except Exception:
                pass
        line = _pick(POSTERN_CAUGHT_LINES, f"postern_c|{war['id']}|{today}")
        _journal(conn, "The letter out by the postern was taken, and the "
                       "man with it.", f"leaguer_postern_{war['id']}_{today}")
    else:
        line = _pick(POSTERN_OUT_LINES, f"postern_o|{war['id']}|{today}")
        _journal(conn, "Word went out by the postern in a drover's coat. "
                       "Now the liege knows, if the road was kind.",
                 f"leaguer_postern_{war['id']}_{today}")
    return {"ok": True, "scene": _scene(
        "leaguer", "The postern", [line],
        _chips(("open", "Back to the walls")))}


def _act_yield(conn, war, det, sg, today):
    if war.get("status") != "raging":
        return _deflect("the war has ended over your head")
    _pid, ptitles = we._player_and_titles(conn)
    tset = set(ptitles or ())
    is_leader_goal = (war.get("defender_title") in tset
                      and (not sg or not sg.get("target_title")
                           or sg.get("target_title") == war.get("goal_title")))
    if is_leader_goal:
        try:
            we._make_peace(conn, war, "attacker", today, [])
        except Exception as exc:
            print(f"[leaguer] yield peace failed: {exc}")
            return _deflect("the herald is not at the gate to take an answer")
        _journal(conn, "You gave up the keys. The terms were read by a clerk "
                       "and held to the letter.", f"leaguer_keys_{war['id']}")
        lines = [ENDING_KEYS_LINES[0]]
    else:
        ha = (we._hosts_of(conn, war["id"]) or {}).get("attacker")
        if not sg or sg.get("fallen_day") or not ha:
            return _deflect("the herald is not at the gate to take an answer")
        was_town = sg.get("stage") == "town"
        try:
            we._siege_fall(conn, war, det, sg, ha, today, [], how="yield")
        except Exception as exc:
            print(f"[leaguer] castle yield failed: {exc}")
            return _deflect("the herald is not at the gate to take an answer")
        war_after = _war_row(conn, war["id"]) or {}
        sg_after = we._det(war_after.get("detail")).get("siege") or {}
        if (war_after.get("status") == "raging"
                and sg_after.get("invest_day") == sg.get("invest_day")
                and not sg_after.get("fallen_day")
                and sg_after.get("stage") == sg.get("stage")
                and sg_after.get("target_title") == sg.get("target_title")):
            return _deflect("the herald is not at the gate to take an answer")
        _journal(conn, "You gave up the keys to these walls on terms; the "
                       "household was spared.",
                 f"leaguer_keys_{war['id']}_{sg.get('target_title') or today}")
        if was_town and sg_after.get("stage") == "castle" and not sg_after.get("fallen_day"):
            lines = ["You open the town gates on terms and draw your men "
                     "back behind the castle wall. The siege of the castle begins."]
        elif war_after.get("status") == "raging":
            lines = [ENDING_KEYS_LINES[0],
                     "The war goes on elsewhere; these walls are out of it."]
        else:
            lines = [ENDING_KEYS_LINES[0]]
    st = we._load_state(conn)
    sess = st.get("leaguer") or {}
    sess.update({"war_id": war["id"], "day": today, "phase": "done",
                 "done": True})
    _save_session(conn, sess, state=st)
    return {"ok": True, "scene": _scene(
        "done", "Your own gate", lines, [], done=True)}


# --- the escalade ----------------------------------------------------------

def _act_escalade_open(conn, st, war, det, sg, today):
    if not sg or sg.get("fallen_day"):
        return _deflect("no ladders stand at your walls")
    ap = det.get("assault_pending") or {}
    if int(ap.get("day") or 0) != today:
        return _deflect("the walls are loud but the ladders are not up "
                        "today")
    sess = {"war_id": war["id"], "day": today, "phase": "esc_station",
            "station": "", "held": None, "band": "", "done": False}
    _save_session(conn, sess, state=st)
    return {"ok": True, "scene": _scene(
        "esc_station", "The walls",
        [ESCALADE_OPENERS[0],
         "Where you stand now is the whole of what you decide today — "
         "and everyone will know where that was."],
        _chips(("station_walls", "Take the wall-walk with the men"),
               ("station_gatehouse", "Stand over the gate"),
               ("station_keep", "Bar the keep with your family")))}


def escalade_band(war_id, day_ord, pid, station, held,
                  *, martial_bonus=0, gear_bonus=0, cond_pen=0, vamp_bonus=0):
    """The personal cost of the escalade, pure — keyed BEFORE the station
    was chosen (agency shifts thresholds, never rerolls). NO DEATH BAND
    anywhere: a falling castle captures, never kills (v1 rule). Probe
    section X sweeps this directly."""
    base = 1 + int(we.h01(f"escalade|{war_id}|{day_ord}|{pid}") * 100)
    total = (base + ESCALADE_STATION_MODS.get(station or "keep", 0)
             + (ESCALADE_HELD_MOD if held else -10)
             + int(martial_bonus or 0) + int(gear_bonus or 0)
             - abs(int(cond_pen or 0)) + int(vamp_bonus or 0))
    if total >= ESCALADE_BAND_UNSCATHED:
        return "unscathed", total
    if total >= ESCALADE_BAND_MINOR:
        return "minor", total
    return "grave", total


def _act_escalade_station(conn, st, sess, war, det, sg, today, action):
    if not sess or sess.get("done") or sess.get("phase") != "esc_station" \
            or int(sess.get("day") or 0) != today:
        return _deflect("the walls did not wait")
    station = {"station_walls": "walls", "station_gatehouse": "gatehouse",
               "station_keep": "keep"}[action]
    sess["station"] = station
    # The ladders come — the ledger's own storm resolves NOW, today's keys.
    out = None
    try:
        out = we.resolve_armed_assault(conn, war, [])
    except Exception as exc:
        print(f"[leaguer] escalade resolve failed: {exc}")
    war2 = _war_row(conn, war["id"]) or war
    det2 = we._det(war2.get("detail"))
    sg2 = det2.get("siege") or {}
    # P11 (review BLOCKER 3): a breach of the TOWN wall (the siege's first stage) is not the castle's - the men
    # fall back behind the castle gate; it never opens the hall-doors scene, the gate fight or captivity.
    # P11 F3: a town wall lost TODAY counts even when found after the fact (a traitor's gate resolved it first)
    town_lost = (bool(out and out.get("town_fell"))
                 or int(sg2.get("town_fallen_day") or 0) == int(today)) and not sg2.get("fallen_day")
    breached = (bool(out and out.get("breached")) and not town_lost) or \
        bool(sg2.get("fallen_day"))
    sess["held"] = not breached and not town_lost
    sess["town_lost"] = bool(town_lost)      # P11 F2: the close and a resume read it (never the wall-held lines)

    if breached and bool(out and out.get("via_gate")):
        # C8 (user c8.1 C): a traitor's gate let them in - the lord does not
        # stand at a canned doors scene; he FIGHTS at the hall doors (Epic B).
        fought = _gate_fight_scene(conn, st, sess, war2, today,
                                   woken=False)
        if fought:
            return fought

    pid, _t = we._player_and_titles(conn)
    emods = wfd.personal_combat_mods(conn, pid, night_bonus=True)
    band, _total = escalade_band(war["id"], today, pid, station,
                                 sess["held"], **emods)
    sess["band"] = band
    if pid and band in ("minor", "grave"):
        dh = wfd.WOUND_MINOR_HEALTH if band == "minor" \
            else wfd.WOUND_GRAVE_HEALTH
        conn.execute("MATCH (c:Character {id: $c}) SET c.health = "
                     "CASE WHEN c.health + $dh < $fl THEN $fl "
                     "ELSE c.health + $dh END",
                     {"c": pid, "dh": dh, "fl": wfd.WOUND_HEALTH_FLOOR})
        try:
            from db import conditions
            now_min = 0
            if conn is not None:
                try:
                    from db import drama_engine as _de
                    now_min = int(_de.now_abs(conn))
                except Exception:
                    pass
            if not now_min and today:
                now_min = int(today) * 1440
            # The field battle's bands (war_field._apply_outcome): minor 2, grave 4.
            conditions.add(conn, pid, "wound", 4 if band == "grave" else 2, now_min,
                           source="battle", detail="a wound taken on the ladders",
                           hp_cost=0)
        except Exception as exc:
            print(f"[war_leaguer] escalade wound condition skipped: {exc}")
        if band == "grave":
            row = we._one(conn, "MATCH (c:Character {id: $c}) "
                                "RETURN c.physical_traits", {"c": pid})
            traits = list(row[0] or []) if row else []
            if "Old Wound" not in traits:
                conn.execute("MATCH (c:Character {id: $c}) "
                             "SET c.physical_traits = $t",
                             {"c": pid, "t": traits + ["Old Wound"]})

    lines = [ESCALADE_STATION_LINES[station]]
    if breached:
        sess["phase"] = "esc_final"
        _save_session(conn, sess, state=st)
        lines.append(ESCALADE_BREACH_LINES[station])
        lines.append(FINAL_STAND_LINES[0])
        return {"ok": True, "scene": _scene(
            "esc_final", "The hall doors", lines,
            _chips(("stand_at_the_doors",
                    "Stand at the doors until they force them"),
                   ("lay_down_sword", "Lay down your sword")))}
    sess["phase"] = "esc_close"
    _save_session(conn, sess, state=st)
    if town_lost:
        lines.append(TOWN_WALL_LOST_LINE)
        return {"ok": True, "scene": _scene(
            "esc_close", "The castle gate", lines,
            _chips(("see_it_out", "See the day out")))}
    lines.append(ESCALADE_HELD_LINES[station])
    coda = {"unscathed": "You come off the wall whole.",
            "minor": "You come off the wall with a cut you cannot place.",
            "grave": "You come off the wall carried, and the leech does "
                     "not like the wound."}[band]
    lines.append(coda)
    _journal(conn, f"The storm came over the wall and was thrown back. "
                   f"You stood at the {station.replace('_', ' ')}, and "
                   f"the men saw it.",
             f"leaguer_held_{war['id']}_{today}")
    return {"ok": True, "scene": _scene(
        "esc_close", "The walls", lines,
        _chips(("see_it_out", "See the day out")))}


# --- the traitor's gate (C8, user c8.1) ------------------------------------
# A gate unbarred from within (plot_betray.strike_open_gate stamps
# sg['gate_opened']; war_engine._resolve_assault adds GATE_OPENED_BREACH to the
# outer-wall breach and says via_gate when it was the gate that let them in).
# When the lord is home he fights at the hall doors in an interactive Epic B
# fight, woken into it if the storm found him asleep. Narration is fixed; the
# fight itself is Epic B's.

GATE_FIGHT_LINES = (
    "The postern was never barred. They are in the yard before the bell, "
    "and the first of them is already at the hall doors.",
)
GATE_WAKE_NOTE = ("A shout in the yard, then boots on the stair. You wake to "
                  "the hall doors going in.")
GATE_FIGHT_HELD_LINE = ("You held the hall doors until the yard was clear. "
                        "The gate is theirs all the same.")
_GATE_HOOK = False


def _ensure_gate_hook():
    """Register the end hook once (the fight module forgets hooks across a
    restart; start_gate_fight and arm_escalade re-arm it)."""
    global _GATE_HOOK
    if _GATE_HOOK:
        return
    try:
        from db import fight
        if callable(getattr(fight, "add_end_hook", None)):
            fight.add_end_hook(on_gate_fight_ended)
            _GATE_HOOK = True
    except Exception as exc:
        print(f"[leaguer] gate fight hook not registered: {exc}")


def _dead(conn, cid):
    row = we._one(conn, "MATCH (c:Character {id: $c}) "
                        "RETURN coalesce(c.is_dead, false)", {"c": cid})
    return (not row) or bool(row[0])


def _gate_attackers(conn, war, sg):
    """The living souls who come through the gate: the besieging host's
    commander and the traitor himself. [(cid, aim)] - never the player."""
    pid, _t = we._player_and_titles(conn)
    out = []
    try:
        ha = we._hosts_of(conn, war["id"]).get("attacker") or {}
        cmd = str(ha.get("commander_cid") or "")
        if cmd and cmd != pid and not _dead(conn, cmd):
            out.append((cmd, "subdue"))        # a falling castle captures
    except Exception as exc:
        print(f"[leaguer] gate attackers skipped: {exc}")
    traitor = str(((sg or {}).get("gate_opened") or {}).get("by") or "")
    if traitor and traitor != pid and traitor not in [c for c, _a in out]:
        try:
            if not _dead(conn, traitor):
                out.append((traitor, "hurt"))
        except Exception:
            pass
    return out


def start_gate_fight(conn, war, today, *, locations=None, events_out=None,
                     woken=False):
    """Begin the interactive fight at the hall doors. -> fight.start's result
    (ok, interactive, fight_id, state) or None when no fight can be made (no
    attacker to fight, the player not found, a fight already on) - the caller
    then falls back to the canned doors scene."""
    from db import fight
    pid, _t = we._player_and_titles(conn)
    if not pid:
        return None
    det = we._det(war.get("detail"))
    atk = _gate_attackers(conn, war, det.get("siege") or {})
    if not atk:
        return None
    row = we._one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                        "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                  {"c": pid})
    room = str(row[0]) if row else ""
    loc = dict(locations) if isinstance(locations, dict) else {}
    loc[pid] = loc.get(pid) or room
    room = loc[pid]
    for c, _a in atk:
        loc[c] = room            # live memory only; no LOCATED_IN rewritten
    aims = {c: a for c, a in atk}
    aims[pid] = "defend"
    _ensure_gate_hook()
    now_min = int(today) * 1440 + (4 * 60 if woken else 6 * 60)
    try:
        res = fight.start(conn, [c for c, _a in atk], [pid], kind="steel",
                          room_id=room, now_min=now_min, aims=aims,
                          surprise="a" if woken else "", locations=loc,
                          events_out=events_out,
                          meta={"war_leaguer": "gate", "war_id": war["id"]})
    except Exception as exc:
        print(f"[leaguer] gate fight failed to start: {exc}")
        return None
    if not res or not res.get("ok"):
        return None
    # He sees who it is that stands at his doors: the traitor is known.
    traitor = str((det.get("siege", {}).get("gate_opened") or {}).get("by")
                  or "")
    if traitor:
        try:
            from db import deeds
            deeds.learn(conn, pid, f"deed_opened_gate_"
                        f"{det['siege']['gate_opened'].get('plot_id')}",
                        "saw", now_min, queue=False)
        except Exception as exc:
            print(f"[leaguer] traitor not learned: {exc}")
    return res


def _gate_fight_scene(conn, st, sess, war, today, *, woken):
    res = start_gate_fight(conn, war, today, woken=woken)
    if not res:
        return None
    sess["phase"] = "esc_fight"
    sess["fight_id"] = str(res.get("fight_id") or "")
    sess["done"] = False
    _save_session(conn, sess, state=st)
    lines = ([GATE_WAKE_NOTE] if woken else []) + [GATE_FIGHT_LINES[0]]
    return {"ok": True, "fight": res.get("state"),
            "fight_id": sess["fight_id"],
            "scene": _scene("esc_fight", "The hall doors", lines, [])}


def trigger_betrayed_gate(conn, now_min, *, locations=None, events_out=None):
    """The wake path (mirrors plot_strike.maybe_trigger_pastime_sleep_ambush):
    a traitor's gate is open on the player's siege and the lord is asleep at
    home when the storm comes. Resolve today's storm through the ledger's own
    keys; when the gate let them in, wake him into the fight. -> {ok, woken,
    fight_id, state, note, events} or None (no live gate / not home / the wall
    held). Main calls it where a sleeping lord's day would otherwise pass
    (end_scene / pastime sleep)."""
    war, det, sg = _player_siege(conn)
    if not war or not sg or sg.get("fallen_day") or not we.gate_open_live(sg):
        return None
    if not in_walls(conn):
        return None
    today = int(now_min) // 1440
    if int(sg.get("last_assault_day") or 0) >= today:
        return None
    det["assault_pending"] = {"day": today}
    _set_det(conn, war, det)
    # resolve_armed_assault reads the ROW's detail: hand it the row as written, or it finds nothing armed
    # (C8 Part 7 found the first call a no-op that left the storm for the daily sweep - no wake, no fight)
    war = _war_row(conn, war["id"]) or war
    evs = events_out if events_out is not None else []
    try:
        out = we.resolve_armed_assault(conn, war, evs)
    except Exception as exc:
        print(f"[leaguer] sleeping storm failed: {exc}")
        return None
    if out and out.get("town_fell"):
        # P11: the TOWN wall went in the night - never the hall doors or captivity (BLOCKER 3). F3: a leaguer
        # scene open on this war closes on the castle gate (never "the wall held" when he next picks a station)
        st0 = we._load_state(conn)
        sess = st0.get("leaguer") or None
        if sess and not sess.get("done") and sess.get("war_id") == war["id"] \
                and sess.get("phase") in ("esc_station", "esc_close"):
            sess.update({"phase": "esc_close", "held": False, "town_lost": True})
            _save_session(conn, sess, state=st0)
        return None
    if out and out.get("breached") and not out.get("via_gate"):
        # The wall went by plain storm while he slept: he wakes to the same
        # scene a waking lord meets on a breach - the hall doors, stand or
        # lay down the sword (the esc_final cursor) - and the fall's events
        # are kept in evs, never discarded.
        evs.insert(0, GATE_WAKE_NOTE)
        st0 = we._load_state(conn)
        _save_session(conn, {"war_id": war["id"], "day": today,
                             "phase": "esc_final", "station": "keep",
                             "held": False, "done": False}, state=st0)
        # He is WOKEN, without a fight: callers interrupt the sleep and the war bar
        # carries the esc_final scene; no fight_id, so nobody opens a combat overlay for it.
        return {"ok": True, "woken": True, "kind": "breached", "fight_id": "",
                "state": None, "note": GATE_WAKE_NOTE, "events": evs}
    if not (out and out.get("breached") and out.get("via_gate")):
        return None
    war2 = _war_row(conn, war["id"]) or war
    res = start_gate_fight(conn, war2, today, locations=locations,
                           events_out=evs, woken=True)
    if not res:
        return None
    st = we._load_state(conn)
    sess = {"war_id": war["id"], "day": today, "phase": "esc_fight",
            "fight_id": str(res.get("fight_id") or ""), "done": False}
    _save_session(conn, sess, state=st)
    return {"ok": True, "woken": True, "kind": "ambushed",
            "fight_id": sess["fight_id"], "state": res.get("state"),
            "note": GATE_WAKE_NOTE, "events": evs}


def on_gate_fight_ended(conn, outcome, now_min, events_out=None,
                        locations=None):
    """The fight at the hall doors is over. He is taken with his castle (the
    captivity stub) unless he held the doors or got away; dead, the death
    engine owns it. Never raises into the fight teardown."""
    meta = (outcome or {}).get("meta") or {}
    if meta.get("war_leaguer") != "gate":
        return
    _settle_gate_fight(conn, str(meta.get("war_id") or ""),
                       (outcome or {}).get("fighters") or {},
                       int(now_min) // 1440, locations=locations)


def _settle_gate_fight(conn, war_id, fighters, today, locations=None):
    pid, _t = we._player_and_titles(conn)
    st = we._load_state(conn)
    sess = st.get("leaguer") or {}
    if sess.get("phase") == "esc_fight":
        sess.update({"phase": "done", "done": True})
        st["leaguer"] = sess
    pf = (fighters or {}).get(pid) or {}
    war2 = _war_row(conn, war_id) if war_id else None
    if pf.get("dead") or not pid:
        we._save_state(conn, st)
        return
    taken = bool(pf.get("yielded") or pf.get("restrained")
                 or (pf.get("out") and not pf.get("fled")) or not fighters)
    if taken and war2 and war2.get("status") == "raging":
        wfd._captivity_begin(conn, war2, today, st,
                             captor=war2.get("attacker_title") or None,
                             locations=locations)
        _journal(conn, "You fought at the hall doors until you could not, "
                       "and were taken with your castle.",
                 f"leaguer_gate_taken_{war_id}_{today}")
    else:
        _journal(conn, GATE_FIGHT_HELD_LINE,
                 f"leaguer_gate_held_{war_id}_{today}")
    we._save_state(conn, st)


def _act_escalade_close(conn, st, sess, war, det, sg, today):
    if not sess or sess.get("phase") != "esc_close":
        return _deflect("the day is already seen out")
    sess["phase"] = "done"
    sess["done"] = True
    _save_session(conn, sess, state=st)
    if sess.get("town_lost"):
        return {"ok": True, "scene": _scene(
            "done", "The castle gate", [TOWN_LOST_CLOSE_LINE], [], done=True)}
    return {"ok": True, "scene": _scene(
        "done", "Your own walls",
        [HELD_GLORY_LINES[0]], [], done=True)}


def _act_final_stand(conn, st, sess, war, det, sg, today, action):
    if not sess or sess.get("phase") != "esc_final":
        return _deflect("the doors have already answered")
    sess["phase"] = "done"
    sess["done"] = True
    _save_session(conn, sess, state=st)
    war2 = _war_row(conn, war["id"])
    still_raging = bool(war2 and war2.get("status") == "raging")
    if action == "stand_at_the_doors":
        _journal(conn, "You stood at the hall doors until they were "
                       "forced, and every man of theirs in the yard "
                       "will tell of it.",
                 f"leaguer_doors_{war['id']}_{today}")
    else:
        _journal(conn, "You gave up your sword at the hall doors, and "
                       "the household was spared to the letter.",
                 f"leaguer_sword_{war['id']}_{today}")
    if still_raging:
        # Taken with his castle — the captivity stub owns the rest.
        stt = we._load_state(conn)
        wfd._captivity_begin(conn, war2, today, stt,
                             captor=war2.get("attacker_title") or None)
        we._save_state(conn, stt)
        return {"ok": True, "scene": _scene(
            "done", "The hall doors", [CAPTURED_CODA], [], done=True)}
    # The fall's score ended the war before the doors gave — the terms
    # were struck while the ladders were still up; nobody is taken.
    return {"ok": True, "scene": _scene(
        "done", "The hall doors",
        ["Before the oak gives, the shouting outside changes: the terms "
         "are struck, the war is over, and the men at your doors are "
         "suddenly guests nobody invited. The household is spared."],
        [], done=True)}


def _war_row(conn, war_id):
    keys = ("id", "cb", "attacker_title", "defender_title", "goal_title",
            "claimant_cid", "started_day", "status", "score", "tier",
            "holy", "detail")
    r = we._one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.id, w.cb, "
                      "w.attacker_title, w.defender_title, w.goal_title, "
                      "w.claimant_cid, w.started_day, w.status, w.score, "
                      "w.tier, w.holy, w.detail", {"id": war_id})
    return dict(zip(keys, r)) if r else None


def _scene_for(conn, war, det, sg, sess):
    """Resume the escalade cursor after refresh/crash/restart."""
    phase = sess.get("phase")
    if phase == "esc_station":
        return _scene(
            "esc_station", "The walls",
            [ESCALADE_OPENERS[0]],
            _chips(("station_walls", "Take the wall-walk with the men"),
                   ("station_gatehouse", "Stand over the gate"),
                   ("station_keep", "Bar the keep with your family")))
    if phase == "esc_final":
        return _scene(
            "esc_final", "The hall doors", [FINAL_STAND_LINES[0]],
            _chips(("stand_at_the_doors",
                    "Stand at the doors until they force them"),
                   ("lay_down_sword", "Lay down your sword")))
    if phase == "esc_fight":
        _ensure_gate_hook()
        return _scene("esc_fight", "The hall doors", [GATE_FIGHT_LINES[0]],
                      [])
    if phase == "esc_close" and sess.get("town_lost"):
        return _scene("esc_close", "The castle gate", [TOWN_WALL_LOST_LINE],
                      _chips(("see_it_out", "See the day out")))
    if phase == "esc_close":
        return _scene("esc_close", "The walls",
                      [ESCALADE_HELD_LINES.get(sess.get("station")
                                               or "walls")],
                      _chips(("see_it_out", "See the day out")))
    return _scene("done", "Your own walls", ["The walls keep their own."],
                  [], done=True)


# ---------------------------------------------------------------------------
# Hearth talk under the leaguer — spliced like seed_war_talk; gated on the
# SIEGE INTERVAL as-of the seeded day (never current state), so drama's
# catch-up replay seeds identically under daily play and jumps.
# ---------------------------------------------------------------------------

LEAGUER_TALK_CHANCE = 0.5
LEAGUER_BEATS = ("wall_watch", "the_ration_table", "wounded_in_the_hall")


def seed_leaguer_talk(conn, fort_id, day, roster, pools):
    """One additive leaguer beat on days the player's county lay invested.
    Pure function of (fort, day, WarNode rows); idempotent by event id."""
    day_ord = day.toordinal()
    live = False
    for goal, detail in we._rows(
            conn, "MATCH (w:WarNode) RETURN w.goal_title, w.detail"):
        det = we._det(detail)
        sg = det.get("siege") or {}
        if not sg.get("player") or not sg.get("invest_day"):
            continue
        start = int(sg["invest_day"])
        end = int(sg.get("fallen_day") or 0) or None
        if start <= day_ord and (end is None or day_ord <= end):
            live = True
            break
    if not live:
        return 0
    if we.h01(f"{fort_id}|{day.isoformat()}|leaguer_talk") \
            >= LEAGUER_TALK_CHANCE:
        return 0
    from db import drama_engine as dr
    from datetime import timedelta
    kind = LEAGUER_BEATS[int(we.h01(f"leaguer_kind|{fort_id}|{day_ord}")
                             * len(LEAGUER_BEATS)) % len(LEAGUER_BEATS)]
    ev_id = f"ev_{fort_id}_{day_ord}_leaguer0"
    if dr._event_exists(conn, ev_id):
        return 0
    recent = dr._recent_events(
        conn, fort_id, day - timedelta(days=dr.PAIR_COOLDOWN_DAYS + 1))
    cast = dr._cast_beat(conn, fort_id, day, 90, kind, roster, recent)
    if not cast:
        return 0
    a, b = cast
    return 1 if dr._create_beat_event(conn, fort_id, ev_id, kind, a, b,
                                      day, pools) else 0


# ---------------------------------------------------------------------------
# Siege life (S1a-B): stress, garrison desertion, NPC sally flight & hostages.
# ---------------------------------------------------------------------------
_DUTY_ROLES = frozenset({"guard", "knight", "captain", "marshal", "watchman", "watch_sergeant", "man_at_arms", "soldier", "sergeant"})
_SERVANT_ROLES = frozenset({"servant", "maid", "cook", "page", "stablehand", "groom", "scullion", "steward", "porter", "chamberlain"})


def _say_hh(conn, fact, subjects, origin, kind, at_min, urgent=False, room_id=None):
    try:
        from db import word
        word.send_word(conn, facts=[fact], subjects=subjects, origin_id=origin or "", scope="household",
                       kind=kind, at_minute=int(at_min), urgent=urgent, room_id=room_id or None)
    except Exception: pass

def _fort_lord(conn, fort, war, sg):
    try:
        if fort:
            from db import household_roles as hr
            lord = str(hr.lord_of_keep(conn, fort) or "")
            if lord: return lord
        from db import dungeon
        return str(dungeon.ruler_of_title(conn, str((sg or {}).get("target_title") or (war or {}).get("defender_title") or "")) or "")
    except Exception: return ""

def _hostage_rel(conn, lord_cid, title_id, cid):
    """Close relation to `lord_cid`: 'spouse' | 'heir' | 'kin' | 'officer' | ''."""
    if not lord_cid or not cid or str(lord_cid) == str(cid): return ""
    if we._one(conn, "MATCH (a:Character {id: $l})-[:MARRIED_TO]-(b:Character {id: $c}) RETURN b.id ORDER BY b.id LIMIT 1", {"l": lord_cid, "c": cid}):
        return "spouse"
    q_h, p_h = (("MATCH (c:Character {id: $c})-[:HEIR_TO]->(t:TitleNode {id: $t}) RETURN t.id ORDER BY t.id LIMIT 1", {"c": cid, "t": title_id}) if title_id
                else ("MATCH (c:Character {id: $c})-[:HEIR_TO]->(t:TitleNode)<-[:HOLDS_TITLE]-(l:Character {id: $l}) RETURN t.id ORDER BY t.id LIMIT 1", {"c": cid, "l": lord_cid}))
    if we._one(conn, q_h, p_h): return "heir"
    try:
        from db import dungeon
        if dungeon._close_kin(conn, lord_cid, cid): return "kin"
    except Exception: pass
    if we._one(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.council_of, '') = $l RETURN c.id ORDER BY c.id LIMIT 1", {"c": cid, "l": lord_cid}):
        return "officer"
    return ""

def _enclosure_souls(conn, fort, sg):
    from db import roster
    allowed, cands, guest_cids = set(roster.fort_tree_ids(conn, fort)), {m["id"] for m in roster.fort_roster(conn, fort, deep=True) if m.get("id")}, set()
    try:
        from db import guests
        guest_cids = set(guests.lodged_at(conn, fort) or ()); cands.update(guest_cids)
    except Exception: pass
    if siege_stage(sg) == "town" and sg.get("town_loc"):
        tloc = str(sg["town_loc"]); allowed.add(tloc)
        try:
            from db import town_growth as tg
            for sid, grp in (tg._residents(conn, tloc) or {}).items(): allowed.add(sid); cands.update(grp or ())
            allowed.update(r[0] for r in we._rows(conn, "MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) RETURN r.id", {"t": tloc}))
        except Exception: pass
    if not cands: return [], set()
    skip = {r[0] for r in we._rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) RETURN DISTINCT c.id")}
    try:
        import tick_engine as _te; from db.journey_runtime import travelling_cids
        if getattr(_te, "_conn", None) is not None: skip.update(travelling_cids(_te._load_journeys(hydrate=False)))
    except Exception: pass
    keep = [cid for cid, lid in we._rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, l.id ORDER BY c.id", {"ids": sorted(cands)})
            if cid not in skip and lid in allowed]
    return keep, (guest_cids & set(keep))

def siege_wants_out(conn, cid, day_ord=None):
    if not cid or conn is None: return False
    val = (we._load_state(conn).get("siege_wants_out") or {}).get(str(cid))
    return val is not None and int(val) >= (int(day_ord) if day_ord is not None else _today(conn))

def siege_stress_pass(conn, day_ord):
    """Daily affect.feel siege stress for living souls inside each besieged enclosure (replays missed days up to 30d)."""
    try:
        from db import needs as _needs
        if getattr(_needs, "SPAN_SUSPEND", False): return {"souls": 0, "marked": 0, "days": 0, "skipped": "span"}
    except Exception: pass
    d_end = int(day_ord); st = we._load_state(conn); cur = int(st.get("siege_stress_day") or 0)
    if cur >= d_end: return {"souls": 0, "marked": 0, "days": 0, "skipped": "done"}
    clear_besieged_cache(); sieges = _live_sieges(conn)
    if not sieges: return {"souls": 0, "marked": 0, "days": 0}
    from db import affect, temp_traits_engine as tte
    min_inv = min(int(sg.get("invest_day") or d_end) for _w, _d, sg, _f in sieges)
    start_d = max(d_end if cur <= 0 else max(cur + 1, d_end - 30), min_inv)
    wants = {k: int(v) for k, v in (st.get("siege_wants_out") or {}).items() if int(v) >= start_d}
    n_souls = n_marked = days_run = 0
    for d in range(start_d, d_end + 1):
        days_run += 1; now_min = d * 1440 + 480
        for war, _det_, sg, fort in sieges:
            if d < int(sg.get("invest_day") or d): continue
            tier, _dl, empty = _siege_food_info(sg, d)
            frac = _prog_now(war, sg, d, conn=conn) / float(we.SIEGE_FALL_PROGRESS)
            base = {"full": 2, "half": 5, "scraping": 9}.get(tier, 2) + (4 if empty else 0) + (4 if frac >= 0.70 else (2 if frac >= 0.35 else 0))
            if sg.get("feast_done"): base = max(1, base - 2)
            cids, _g = _enclosure_souls(conn, fort, sg)
            if not cids: continue
            for cid, cur_s, vis, hid, phys in we._rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, coalesce(c.stress, 0), c.visible_traits, c.hidden_traits, c.physical_traits ORDER BY c.id", {"ids": cids}):
                tr = set(vis or ()) | set(hid or ()) | set(phys or ())
                mult = (0.65 if "Brave" in tr else 1.0) * (0.75 if "Calm" in tr else 1.0) * (0.85 if tr & {"Content", "Patient"} else 1.0) * (1.45 if "Craven" in tr else 1.0) * (1.25 if "Frail" in tr else 1.0) * (1.15 if tr & {"Shy", "Paranoid", "Paranoid Personality"} else 1.0)
                delta = max(1, int(round(base * mult)))
                new_s = affect.feel(conn, cid, stress=delta, now_min=now_min, why="the siege", tag="siege")
                n_souls += 1
                if (int(cur_s or 0) + delta >= affect.BREAK_AT and new_s == affect.BREAK_SPENT) or (new_s is not None and int(new_s) >= 80):
                    wants[cid] = d + 3; tte.add_temp_trait(conn, cid, "SiegeDread", 3 * 1440, now_min, source="siege", detail="the siege presses in"); n_marked += 1
    st = we._load_state(conn); st["siege_wants_out"] = wants; st["siege_stress_day"] = d_end; we._save_state(conn, st)
    return {"souls": n_souls, "marked": n_marked, "days": days_run}

def sally_tried_npc(conn, war_id, cid, day, st=None):
    return sally_tried(conn, war_id, day, st=st, cid=cid)


def sally_capture_npc(conn, war, cid, day):
    """Catch an NPC slipping out: defender -> PRISONER_OF attacker (+ hostage alert if kin/spouse/heir/officer); neutral guest -> turned back with stress."""
    if not war or not cid: return None
    pid, ptitles = we._player_and_titles(conn)
    if str(cid) == str(pid or "") or _dead(conn, cid): return None
    from db import affect, dungeon, guests
    if dungeon.edge_of(conn, cid): return None
    w = _war_row(conn, war["id"]) or war; det = we._det(w.get("detail")); sg = det.get("siege") or {}; fort = siege_fort(conn, sg, w)
    atk_tid, def_tid = str(w.get("attacker_title") or ""), str(sg.get("target_title") or w.get("defender_title") or "")
    if not atk_tid or dungeon.ruler_of_title(conn, atk_tid) == cid: return None
    def_lord, war_def_lord = _fort_lord(conn, fort, w, sg), str(dungeon.ruler_of_title(conn, str(w.get("defender_title") or "")) or "")
    rel = _hostage_rel(conn, def_lord, def_tid, cid) or _hostage_rel(conn, war_def_lord, w.get("defender_title") or "", cid)
    is_guest = bool(fort and cid in (guests.lodged_at(conn, fort) or ()))
    is_def = bool(we._one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) WHERE t.id IN $ts RETURN t.id ORDER BY t.id LIMIT 1", {"c": cid, "ts": [x for x in (def_tid, w.get("defender_title")) if x]}))
    cand = we._county_fort(conn, atk_tid); crow = we._one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.type", {"i": cand or ""})
    cfort = cand if crow and crow[0] == "Fortification" else None
    if (is_guest and not rel and not is_def) or not cfort:
        affect.feel(conn, cid, stress=POSTERN_CAUGHT_STRESS, now_min=int(day) * 1440 + 480, why="turned back at the siege lines", tag="siege")
        return {"captive": False, "turned_back": True, "cid": cid, "hostage": False, "rel": ""}
    if not dungeon.capture(conn, cid, atk_tid, int(day), "war", war_id=str(w["id"])): return None
    hostage = False
    if rel and sg:
        nrow = we._one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
        cname = str(nrow[0] if nrow and nrow[0] else cid)
        hl = list(sg.get("hostages") or [])
        if not any(isinstance(h, dict) and h.get("cid") == cid for h in hl):
            hl.append({"cid": cid, "name": cname, "rel": rel, "day": int(day)})
        sg["hostages"] = hl; det["siege"] = sg; _set_det(conn, w, det); hostage = True
        if pid and (pid in (def_lord, war_def_lord) or sg.get("player") or def_tid in set(ptitles or ())):
            _say_hh(conn, f"The besieger's herald cried at the gate that {cname} was taken at the lines and is held hostage.", [cid], fort, "siege_hostage", int(day) * 1440 + 480, urgent=True)
            we._journal(conn, pid, f"{cname} was taken slipping past the lines; the enemy herald cried it before the gate.", f"siege_hostage_{w['id']}_{cid}_{int(day)}")
    return {"captive": True, "turned_back": False, "cid": cid, "fort": cfort, "hostage": hostage, "rel": rel}


def siege_flight_want(conn, war, sg, fort, cid, day, *, traits=None, stress=0, roles=None, is_guest=False, lord_cid="", wants_out=False):
    tier, _dl, empty = _siege_food_info(sg, day)
    frac = min(1.0, _prog_now(war, sg, day, conn=conn) / float(we.SIEGE_FALL_PROGRESS))
    w = {"full": 0.01, "half": 0.06, "scraping": 0.16}.get(tier, 0.01) + (0.18 if empty else 0.0) + 0.12 * frac
    w += (0.15 if int(stress or 0) >= 80 else (0.07 if int(stress or 0) >= 60 else 0.0)) + (0.18 if wants_out else 0.0)
    tr = set(traits or ()); rl = {str(r).strip().lower() for r in (roles or ())}
    w += (0.14 if "Craven" in tr else 0.0) + (0.05 if tr & {"Frail", "Shy"} else 0.0) - (0.10 if tr & {"Brave", "Loyal", "Stubborn"} else 0.0)
    w += (0.12 if is_guest else 0.0) - (0.18 if rl & _DUTY_ROLES else 0.0) - (0.25 if lord_cid and str(cid) == str(lord_cid) else 0.0)
    return max(0.0, min(0.70, w))


def _start_npc_escape(conn, cid, cname, fort, dst, esc_id):
    try:
        from db import visits as _vis_esc
        for (vid,) in we._rows(conn, "MATCH (e:EventNode) WHERE e.type = 'visit' AND e.state IN ['staying', 'leaving'] AND e.subject_id = $c RETURN e.id ORDER BY e.id", {"c": cid}):
            vv = _vis_esc._load(conn, vid)
            if vv and (not fort or vv.get("host_fort") == fort):
                _vis_esc._terminal(conn, vv, "broken", "siege_flight")
    except Exception:
        pass
    try:
        from db import noble_travel; import tick_engine
        if noble_travel._engine is not None and noble_travel._conn is not None and tick_engine._conn is not None:
            trip = f"trip_{esc_id}"
            row = noble_travel._build_trip(cid, cname, 1, fort, dst, "npc_escape", trip, {"leader": cid, "companions": [], "guards": []}, visit={"leader": cid, "home_locs": {cid: dst}, "beds": {}, "escape": esc_id})
            if row is not None: tick_engine.register_journey(row); return trip
    except Exception:
        pass
    try:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": dst})
        import sys as _sys; m = _sys.modules.get("main")
        if m and isinstance(getattr(m, "character_locations", None), dict): m.character_locations.pop(cid, None)
    except Exception:
        pass
    return ""


def attempt_npc_sally(conn, war, sg, fort, cid, day, *, now_min=None, room_id="", dark=True):
    """Shared NPC sally resolution for siege_flight_pass and idle_engine's slip_out_sally."""
    d = int(day)
    if not war or not cid or _dead(conn, cid) or sally_tried_npc(conn, war["id"], cid, d): return {"ok": False, "reason": "unavailable"}
    from db import dungeon
    if dungeon.edge_of(conn, cid): return {"ok": False, "reason": "already_captive"}
    mark_sally_tried(conn, war["id"], d, cid=cid)
    nm = int(now_min) if now_min is not None else d * 1440 + 1320
    nrow = we._one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.home_id, '')", {"c": cid})
    cname, home = (str(nrow[0] or cid), str(nrow[1] or "")) if nrow else (cid, "")
    caught = we.h01(f"siege_sally_roll|{war['id']}|{cid}|{d}") < sally_odds(conn, war, heads=1, dark=dark, escaper_cid=cid)
    pid, ptitles = we._player_and_titles(conn); def_lord = _fort_lord(conn, fort, war, sg)
    is_pk = bool(pid and (pid == def_lord or sg.get("player") or (sg.get("target_title") or war.get("defender_title")) in set(ptitles or ())))
    try:
        from db import deeds
        deeds.record(conn, "escape_attempt", cid, victim_id=def_lord or "", crime_key="", facts=["siege_sally", "caught" if caught else "slipped"], deed_id=f"deed_sally_{war['id']}_{cid}_{d}", ref_id=str(war["id"]))
    except Exception:
        pass
    if caught:
        cap = sally_capture_npc(conn, war, cid, d) or {}
        if is_pk and not cap.get("hostage"):
            _say_hh(conn, f"{cname} was caught trying to slip out past the siege lines.", [cid], fort, "siege_flight", nm, room_id=room_id)
        return {"ok": True, "outcome": "captured" if cap.get("captive") else "turned_back", "captured": bool(cap.get("captive")), "hostage": bool(cap.get("hostage"))}
    trow = we._one(conn, "MATCH (n:LocationNode {id: $i}) RETURN n.type", {"i": home}) if (home and home != fort) else None
    dst = home if (trow and trow[0] in ("Fortification", "Settlement", "Village") and besieged_at(conn, home, d) is None) else outside_place(conn, fort)
    if not dst: return {"ok": False, "reason": "no_outside_place"}
    trip = _start_npc_escape(conn, cid, cname, fort, dst, f"sally_{war['id']}_{cid}_{d}")
    if is_pk: _say_hh(conn, f"{cname} slipped out through the sally port in the dark and got clear of the lines.", [cid], fort, "siege_flight", nm, room_id=room_id)
    return {"ok": True, "outcome": "escaped", "dst": dst, "trip": trip}


def siege_flight_pass(conn, day_ord):
    """Cursor-guarded daily pass: keyed garrison desertion + generalized NPC sally flights."""
    d_end = int(day_ord); st = we._load_state(conn); cur = int(st.get("siege_flight_day") or 0)
    out = {"days": 0, "deserted": 0, "attempts": 0, "escaped": 0, "captured": 0}
    if cur >= d_end: return out
    clear_besieged_cache()
    sieges0 = _live_sieges(conn)
    if not sieges0: return out
    min_inv = min(int(sg.get("invest_day") or d_end) for _w, _d, sg, _f in sieges0)
    start_d = max(d_end if cur == 0 else max(cur + 1, d_end - 30), min_inv)
    pid, ptitles = we._player_and_titles(conn); tset = set(ptitles or ())
    for d in range(start_d, d_end + 1):
        out["days"] += 1; wants_map = we._load_state(conn).get("siege_wants_out") or {}
        for war, det, sg, fort in _live_sieges(conn):
            if d < int(sg.get("invest_day") or d): continue
            tier, _dl, empty = _siege_food_info(sg, d); def_lord = _fort_lord(conn, fort, war, sg)
            is_pk = bool(pid and (pid == def_lord or sg.get("player") or (sg.get("target_title") or war.get("defender_title")) in tset))
            gar, def_m = int(sg.get("garrison") or 0), float(sg.get("def_morale", 75.0))
            if gar > 1 and (tier in ("half", "scraping") or empty or def_m < 35.0):
                p_des = (0.12 if tier == "half" else (0.25 if tier == "scraping" else 0.0)) + (0.30 if empty else 0.0) + (max(0.0, 35.0 - def_m) * 0.008)
                if we.h01(f"siege_desert|{war['id']}|{fort}|{d}") < min(0.75, p_des):
                    lost = max(1, min(gar - 1, int(round(gar * (0.02 + 0.05 * we.h01(f"siege_desert_n|{war['id']}|{fort}|{d}")) * (1.8 if empty else 1.0)))))
                    sg["garrison"], sg["def_morale"] = max(1, gar - lost), round(max(0.0, def_m - 2.0), 2)
                    det["siege"] = sg; _set_det(conn, war, det); out["deserted"] += lost
                    if is_pk and pid:
                        we._journal(conn, pid, "Men slipped over the wall in the dark; the morning watch came up short.", f"siege_desert_{war['id']}_{d}")
                        _say_hh(conn, "Men of the garrison slipped over the wall in the night; the morning watch came up short.", [], fort, "siege_desertion", d * 1440 + 420)
            cids, guest_cids = _enclosure_souls(conn, fort, sg)
            if not cids: continue
            for cid, stress, roles, vis, hid, phys in we._rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, coalesce(c.stress, 0), c.roles, c.visible_traits, c.hidden_traits, c.physical_traits ORDER BY c.id", {"ids": cids}):
                if cid == pid or sally_tried_npc(conn, war["id"], cid, d): continue
                is_guest = cid in guest_cids
                if is_pk:
                    rl = {str(r).strip().lower() for r in (roles or ())}
                    if not (is_guest or (rl & _SERVANT_ROLES)) or _hostage_rel(conn, pid, "", cid) in ("spouse", "heir", "kin"): continue
                want = siege_flight_want(conn, war, sg, fort, cid, d, traits=set(vis or ()) | set(hid or ()) | set(phys or ()), stress=stress, roles=roles, is_guest=is_guest, lord_cid=def_lord, wants_out=int(wants_map.get(cid) or 0) >= d)
                if want > 0.02 and we.h01(f"siege_flee|{war['id']}|{cid}|{d}") < want:
                    res = attempt_npc_sally(conn, war, sg, fort, cid, d, dark=True)
                    if res.get("ok"):
                        out["attempts"] += 1
                        if res.get("outcome") == "escaped": out["escaped"] += 1
                        elif res.get("captured"): out["captured"] += 1
        if d % 7 == 0:
            ai_siege_bribe_week(conn, d)
    st = we._load_state(conn); st["siege_flight_day"] = d_end; we._save_state(conn, st)
    return out


def ai_siege_bribe_week(conn, day_ord):
    """Weekly AI besieger gate-bribe attempt (days >= 14, gold >= 600) and AI defender cart raid."""
    from db import dungeon, plot_betray as pb, supply_carts as sc
    day, (pid, pt), out = int(day_ord), we._player_and_titles(conn), {"bribes": 0, "raids": 0}
    tset = set(pt or ())
    for war, _det, sg, fort in _live_sieges(conn):
        if day - int(sg.get("invest_day") or day) >= 14 and not we.gate_open_live(sg) and war.get("attacker_title") not in tset and we._player_belligerent(conn, war) != "attacker":
            atk = str(dungeon.ruler_of_title(conn, war["attacker_title"]) or "")
            if atk and int(purse.balance(conn, (purse.TITLE, war["attacker_title"])) or 0) >= 600 and we.h01(f"ai_gate_bribe|{war['id']}|{day}") < 0.25:
                if pb.offer_gate_bribe(conn, atk, fort, 400, now_min=day * 1440 + 600).get("ok"): out["bribes"] += 1
        dlord = _fort_lord(conn, fort, war, sg)
        if dlord and dlord != pid and war.get("defender_title") not in tset and day - int(sg.get("last_cart_raid_day") or 0) >= sc.COOLDOWN_DAYS \
                and sc.active_enemy_carts(conn, war["id"]) and we.h01(f"ai_sc_raid|{war['id']}|{day}") < 0.30:
            if sc.raid_enemy_carts(conn, war["id"], dlord, day_ord=day).get("hit"): out["raids"] += 1
    return out
