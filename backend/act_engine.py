"""The act lane (The Stage): physical deeds the world truly enacts.

One deterministic primitive — perform_act — executes posture and object
verbs (sit, lie, kneel, stand; doors, listening and mats join in later
milestones) for the player AND for NPCs, in and out of parley, with no LLM
anywhere on the path. Two mouths feed it:

  * the player's right-click        -> POST /api/act (a deed chip in a parley
                                       rides the next chat Send instead)
  * an NPC's structured `acts`      -> parley_turn

A third mouth, the player's typed prose read by `try_prose_act`, is RETIRED:
prose never changes the world (AGENTS.md; docs/deed_channel_contract.md), and
the lord's free-text solo deed box, its last caller, is gone.

An act mid-parley never breaks the parley: it appends to the transcript and
writes the pose stores; the NPC reacts because their body block reads those
stores fresh each turn. Acts REFUSE in-fiction (ok=False + narration, HTTP
200) — never a 4xx, never a dice roll unless the verb is risky.

Time: in parley, only the clock advances (advance_time — the same primitive
dialogue turns bill through; running the idle machinery mid-conversation is
a door we keep shut). Solo, the real tick runs (post_tick, skip_idle).
"""
import json as _json
import re

from fastapi import APIRouter
from pydantic import BaseModel

import world_clock
from db import pose_book, pose_store, posture
from db.ages import is_infant


def _main_module():
    """The LIVE main module (mainref lesson — never import main at module
    scope; under `python main.py` it re-executes and dies on Kuzu's lock)."""
    import mainref
    return mainref.live_main()


router = APIRouter()

_conn = None
_get_locations = None


def configure(conn, get_locations):
    # No ai_client on purpose: the act lane must never learn to want one.
    global _conn, _get_locations
    _conn = conn
    _get_locations = get_locations
    try:                      # GameState.pose_book is a boot-lazy column too
        pose_book.ensure_column(conn)
    except Exception as exc:
        print(f"[act] pose_book column skipped: {exc}")


class ActRequest(BaseModel):
    act: str
    target_id: str | None = None
    door_to: str | None = None
    # Pose staging from the client (the wisp already walked): the act
    # supersedes /api/pose for these verbs — same fields, same billing.
    x: float | None = None
    z: float | None = None
    walked: float = 0.0
    # THE FLOOR (action surfaces, 2026-10-04): a sit, lie or kneel taken on
    # the bare ground or floor, no furnishing — "floor" | "ground" (either
    # word; the room decides which it truly is, ground_for). A target_id of
    # "floor" / "ground" means the same.
    ground: str | None = None
    # THE HOUSE'S BOARD (Living Inn H): which cup or bite a `drink` / `eat` asks
    # for inside a venue — a db/venue_menu key (ale_cup, wine_cup, mead_cup,
    # dram, pottage, roast, supper). Ignored everywhere that is no venue.
    item: str | None = None
    # A kneel's manner (pose_book.KNEEL_MANNERS): "pray" | "homage" | None.
    manner: str | None = None
    # Pay homage (AFK-1129): the soul a homage kneel is paid BEFORE (a Character
    # id in his room; the narration names them). Ignored for any other act.
    before_id: str | None = None


def homage_before_name(pid, cid):
    """The name (as the lord knows them: main.masked_turn_name) of the soul a
    homage kneel is paid before - only one in the lord's own room; None otherwise."""
    if not cid or cid == pid or _get_locations is None:
        return None
    try:
        locs = _get_locations() or {}
        if not locs.get(pid) or locs.get(cid) != locs.get(pid):
            return None
        row = _soul_row(_conn, cid)
        if not row or not row.get("name"):
            return None
        return _main_module().masked_turn_name(pid, cid, row["name"])
    except Exception as exc:
        print(f"[act] homage: whom he kneels before unread ({exc})")
        return None


def ground_for(conn, room_id, asked):
    """The bare ground a body may take HERE, when `asked` names it: the
    room's own noun (deed_menu.ground_of — "ground" under the open sky,
    "floor" indoors), whichever of the two words the caller used. None when
    nothing ground-like was asked, or the room lets no body take the ground
    (the riding column)."""
    a = str(asked or "").strip().lower()
    if a.startswith("the "):
        a = a[4:]
    if a not in pose_book.GROUND_NOUNS:
        return None
    try:
        from db import deed_menu as _dm_g
        return _dm_g.ground_of(conn, room_id)[1]
    except Exception:
        return a


# The verbs a body may take on the bare ground (perform_act's ground lines).
GROUND_VERBS = ("sit", "lie", "kneel")


# Minutes each verb costs (walking billed separately, /api/pose arithmetic).
_ACT_MINUTES = {"sit": 1, "lie": 1, "kneel": 1, "warm": 1, "gaze": 1,
                "work": 1, "stand": 0, "bow": 0, "curtsy": 0,
                "drink": 1, "eat": 1}
# THE CUP AND THE BITE (the deed overhaul, A4). They dispatch BEFORE the
# posture machinery like the light verbs: nothing is claimed, no stance is
# written, the body stays exactly where it was. What moves is the actor's OWN
# sheet — the cups through needs.drink (Tipsy/Drunk fall out of the count),
# hunger through needs.eat — and nobody else's. Until these existed the
# wheel's "A cup of wine" was prose, and the close-of-talk Reckoning guessed
# the drinker from the transcript: it made the lord's mother Drunk off the
# lord's own cup (playtest 2026-09-26).
_CONSUME_ACTS = {"drink", "eat"}
# THE WILD'S FOUR (Open Country, phase 6): forage, fish, walk and sit by the
# water. Target-less acts like a bare bow, but they must not fall into the
# furnishing checks below (which refuse a target-less act with "nothing here
# serves"), so they dispatch BEFORE them, to db/wild_menu: the menu says whether
# this place offers the act now, the dice and the season say what it yields, and
# the minutes are billed here through _finish like every other act. Minutes live
# in wild_menu.MINUTES (one table), not in _ACT_MINUTES.
_WILD_ACTS = {"forage", "fish", "walk", "sit_water", "moonlit_rite"}
# `light` and `snuff` dispatch BEFORE the _ACT_MINUTES gate, like the mat
# verbs — they carry their own cost and their own executor.
_LIGHT_ACTS = {"light", "snuff"}
_DOOR_ACTS = {"open_door", "close_door", "bolt_door", "unbolt_door",
              "lock_door", "unlock_door"}
# Gestures PASS: a beat the room witnesses (eyeshot still fans the line),
# never a held posture — no seat is claimed, no stance is written, and the
# body is back to whatever it was doing before the breath is out.
GESTURE_ACTS = {"bow", "curtsy"}

# Narrations: (second-person, third-person beat). {n} = furniture name,
# lowercased. Third person is the history line other souls witness.
_POSE_LINES = {
    "sit": ("You settle onto the {n}.", "{who} settles onto the {n}."),
    "lie": ("You stretch out on the {n}.", "{who} stretches out on the {n}."),
    "kneel": ("You sink to your knees at the {n}.",
              "{who} sinks to {poss} knees at the {n}."),
    "warm": ("You draw close to the {n}, hands to the fire.",
             "{who} draws close to the {n}, hands to the fire."),
    "gaze": ("You step to the {n} and look out.",
             "{who} steps to the {n}, looking out."),
    # The `work` stance had a phrase in posture.py and no way to reach it from
    # the act lane — there was no verb, so a writing desk offered only "stand".
    "work": ("You settle to work at the {n}.",
             "{who} settles to work at the {n}."),
    "stand": ("You rise to your feet.", "{who} rises to {poss} feet."),
    "bow": ("You bow before the {n}.", "{who} bows."),
    "curtsy": ("You drop a curtsy before the {n}.",
               "{who} drops a curtsy."),
}
# Second person, then the beat a witness sees. A snuffed light is the one
# act in the game whose third-person line other souls may not get to read,
# which is the point of it.
_LIGHT_LINES = {
    "light": ("You set a flame to the {n}.", "{who} lights the {n}."),
    "snuff": ("You pinch out the {n}.", "{who} snuffs the {n}."),
}
_CONSUME_LINES = {
    "drink": ("You drink a cup of wine.", "{who} drinks a cup of wine."),
    "eat": ("You take some bread and eat.", "{who} takes some bread and eats."),
}
# THE GROUND (db/deed_menu's virtual station): a posture taken on the bare
# ground or floor, {n} = "ground" | "floor". Second person, then the beat a
# witness sees.
# PROMPT TEXT — orchestrator owns wording (neutral placeholders).
_POSE_LINES_GROUND = {
    "sit": ("You sit down on the {n}.", "{who} sits down on the {n}."),
    "lie": ("You lie down on the {n}.", "{who} lies down on the {n}."),
    "kneel": ("You kneel on the {n}.", "{who} kneels on the {n}."),
}
_POSE_LINES_BARE = {
    "kneel": ("You sink to your knees.", "{who} sinks to {poss} knees."),
    "stand": ("You rise to your feet.", "{who} rises to {poss} feet."),
    "bow": ("You bow.", "{who} bows."),
    "curtsy": ("You drop a curtsy.", "{who} drops a curtsy."),
}


def _poss_for(conn, actor, pid):
    g = str((actor or {}).get("gender") or (actor or {}).get("sex") or "").strip().lower()
    if not g and conn is not None and pid:
        try:
            res = conn.execute(
                "MATCH (c:Character {id: $cid}) RETURN c.gender", {"cid": pid}
            )
            if res.has_next():
                g = str(res.get_next()[0] or "").strip().lower()
        except Exception:
            g = ""
    if g.startswith("f"):
        return "her"
    if g.startswith("m"):
        return "his"
    return "their"
# THE MANNER OF A KNEEL (pose_book.KNEEL_MANNERS): at a furnishing ({n}), or
# where she stands / on the bare ground (no {n}). {b} = the one knelt before.
_KNEEL_MANNER_LINES = {
    "pray": {"at": ("You kneel at the {n} and pray.",
                    "{who} kneels at the {n} in prayer."),
             "bare": ("You kneel and pray.", "{who} kneels in prayer.")},
    "homage": {"at": ("You go down on one knee by the {n}.",
                      "{who} goes down on one knee by the {n}."),
               "bare": ("You go down on one knee.",
                        "{who} goes down on one knee."),
               "before": ("You go down on one knee before {b}.",
                          "{who} goes down on one knee before {b}.")},
}


_MAT_RE = re.compile(r"pallet|sleeping mat|bedroll", re.I)


# --------------------------------------------------------------------------
# BABES IN ARMS.
#
# A child under db/ages.py INFANT_AGE has no traits, no soul sheet, no idle
# turn and no place on the parley roster, so none of the ordinary ways of
# reaching a soul reach her: not the dialogue lane (she has no words), not
# the consent door (there is nobody to put the question to), not a station
# verb (she is not furniture). These four are the whole of what a lord may do
# with an infant, and they are reflexes like everything else in this file —
# deterministic prose, no dice, no LLM anywhere on the path.
#
# THE ONE VERB FAMILY WHOSE TARGET IS A SOUL. Every other act in here takes
# an AssetPoint; post_act resolves these against Character instead, and no
# other verb will accept a Character id at all (the guard is in post_act).
_INFANT_ACTS = {"hold_infant": 5, "rock_cradle": 5,
                "look_upon_infant": 1, "hand_to_nurse": 1}

# (second person, the third-person beat a witness reads). {name} is the
# child, {obj} her/him, {who} the actor — the same shape _POSE_LINES uses.
_INFANT_LINES = {
    "hold_infant": (
        "You lift {name} from the cradle and hold {obj} against your shoulder.",
        "{who} lifts {name} from the cradle and holds {obj}."),
    "rock_cradle": (
        "You set a hand to the cradle and rock it until {name} settles.",
        "{who} rocks the cradle until {name} settles."),
    "look_upon_infant": (
        "You stand over the cradle and look down at {name} a while.",
        "{who} stands over the cradle, looking down at {name}."),
    "hand_to_nurse": (
        "You give {name} over into the nurse's arms.",
        "{who} gives {name} over to the nurse."),
}


def _soul_row(conn, cid):
    """{id, name, gender, age} for a Character, or None. The age is reckoned
    off GameState the way every other age in the game is."""
    if not cid:
        return None
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $cid}) RETURN c.name, c.gender, c.dob",
            {"cid": cid})
        if not res.has_next():
            return None
        name, gender, dob = res.get_next()
        today = None
        gres = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        if gres.has_next():
            today = gres.get_next()[0]
        age = None
        if dob and today:
            age = today.year - dob.year - (
                (today.month, today.day) < (dob.month, dob.day))
        return {"id": cid, "name": name, "gender": gender, "age": age}
    except Exception as _ex:
        print(f"[act] soul lookup failed: {_ex}")
        return None


def _act_infant(conn, M, actor, act, cid, in_parley=False, before_id=None):
    """Hold, rock the cradle, look upon, or hand over an infant with real state."""
    babe = _soul_row(conn, cid)
    if babe is None:
        return _refuse(act, "There is no such child here.")
    obj, subj = ("her", "She") if str(babe.get("gender") or "").upper().startswith("F") else ("him", "He")
    if not is_infant(babe.get("age")):
        return _refuse(act, "That is no babe in arms.")
    import infant_api as _ia
    locs = _get_locations() if _get_locations else {}
    room, _ic = locs.get(actor["id"]), _ia._ic()
    cur_carrier = _ic.carrier_of(conn, cid) if _ic else None
    if not room or (locs.get(cid) != room and cur_carrier != actor["id"]):
        return _refuse(act, f"{subj} is not at hand.")
    day_ord, minute, _ = _ia._clock(conn)
    who, is_player, extra = actor.get("name") or "Someone", "Player" in (actor.get("roles") or []), {}
    if act == "hold_infant":
        if cur_carrier == actor["id"]:
            return _refuse(act, f"You already hold {babe['name']} in your arms.")
        if is_player:
            blk = _ia._carry_blocked_reason(conn, actor["id"], room, day_ord, minute)
            if blk: return _refuse(act, blk)
        if _ic:
            res = (_ic.hand_over(conn, cur_carrier, actor["id"], cid, day=day_ord, minute=minute)
                   if cur_carrier else _ic.pick_up(conn, actor["id"], cid, room_id=room, day=day_ord, minute=minute))
            if not res.get("ok"):
                return _refuse(act, res.get("error") or res.get("reason") or f"You cannot hold {babe['name']} just now.")
            _ic.soothe_infant(conn, cid, actor["id"], day_ord, minute); locs[cid] = room
        if is_player:
            _ia.mint_infant_met(conn, actor["id"], cid)
            try:
                if actor["id"] in _ia._parents_of(conn, cid):
                    prow = conn.execute("MATCH (p:Character {id: $p}) RETURN p.stress", {"p": actor["id"]})
                    if prow.has_next():
                        conn.execute("MATCH (p:Character {id: $p}) SET p.stress = $s",
                                     {"p": actor["id"], "s": max(0, int(prow.get_next()[0] or 0) - 2)})
            except Exception: pass
        sec = f"You lift {babe['name']} {'from their arms' if cur_carrier else 'into your arms'} and hold {obj} against your shoulder."
        trd = f"*{who} lifts {babe['name']} and holds {obj} close.*"
    elif act == "rock_cradle":
        if cur_carrier: return _refuse(act, f"{babe['name']} is being held, not lying in a cradle.")
        rec = pose_book.peek(conn, cid, day_ord * 1440 + minute)
        st_id = (rec or {}).get("station")
        cradle_sid = next((st_id or a["id"] for a in (affordances_for(conn, room).get("assets") or [])
                           if "cradle" in str(a.get("name") or "").lower() and (not st_id or st_id.startswith(a["id"]))), None)
        if not cradle_sid: return _refuse(act, f"{babe['name']} is not laid in a cradle here.")
        if _ic: _ic.soothe_infant(conn, cid, actor["id"], day_ord, minute)
        extra["rock_station_id"] = cradle_sid
        sec = f"You set a hand to the cradle and rock it gently until {babe['name']} settles."
        trd = f"*{who} rocks the cradle until {babe['name']} settles.*"
    elif act == "look_upon_infant":
        if is_player: _ia.mint_infant_met(conn, actor["id"], cid)
        mood = _ic.infant_mood(conn, cid, day_ord, minute) if _ic else "sleeping"
        mood_w = {"sleeping": "fast asleep", "fussing": "restless and fussing"}.get(mood, "wide-eyed and quiet")
        sec = f"You look upon {babe['name']} {'in arms' if cur_carrier else 'in the cradle'}; {subj.lower()} is {mood_w}."
        trd = f"*{who} looks down at {babe['name']} a while.*"
    elif act == "hand_to_nurse":
        carers = _ic.eligible_carers_in_room(conn, cid, room, exclude_cid=actor["id"]) if _ic else []
        target_c = next((c for c in carers if before_id and c["id"] == before_id), carers[0] if carers else None)
        if not target_c: return _refuse(act, f"There is nobody suitable here to take {obj}.")
        if _ic:
            res = _ic.hand_over(conn, actor["id"], target_c["id"], cid, day=day_ord, minute=minute)
            if not res.get("ok"):
                return _refuse(act, res.get("error") or res.get("reason") or f"Could not hand {babe['name']} over.")
            locs[cid] = room
        sec = f"You give {babe['name']} over into {target_c['name']}'s arms."
        trd = f"*{who} gives {babe['name']} over to {target_c['name']}.*"
    else:
        second, third = _INFANT_LINES[act]
        sec, trd = second.format(name=babe["name"], obj=obj), "*" + third.format(who=who, name=babe["name"], obj=obj) + "*"
    out = _finish(conn, M, act, sec, trd, _INFANT_ACTS[act], in_parley)
    out.update(extra)
    return out


def affordances_for(conn, room_id):
    """What this room truly offers: its AssetPoint furnishings (with the
    stance each serves, and a mat's rolled state) and its adjoining rooms
    (doors). One shape for the matcher, the payload builder and the
    executors."""
    import json as _json
    from db import light_state as _light_state
    out = {"room_id": room_id, "assets": [], "doors": []}
    if not room_id:
        return out
    # The EFFECTIVE state (room lighting): the household's schedule for this
    # room on the live clock, with any hand's override still standing.
    try:
        _rl = _light_state.room_light(conn, room_id)
        _lit_map, _outdoor = _rl.get("lit") or {}, bool(_rl.get("outdoor"))
    except Exception:
        _lit_map, _outdoor = {}, False
    try:
        res = conn.execute(
            "MATCH (r:LocationNode {id: $rid})-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' "
            "RETURN a.id, a.name, a.local_x, a.local_y, a.blob",
            {"rid": room_id})
        _night = None   # the household's night, read once and only if a pallet asks
        while res.has_next():
            aid, name, lx, ly, blob = res.get_next()
            rolled = hand = None
            if name and _MAT_RE.search(name):
                try:
                    b = _json.loads(blob) if isinstance(blob, str) and blob \
                        else (blob or {})
                    hand = b.get("rolled") if isinstance(b, dict) else None
                except Exception:
                    hand = None
                # THE HAND'S WORD, ELSE THE HOUR'S (2026-10-19). An untouched
                # straw pallet defaulted to "laid", the room payload carried
                # that as a hand-set state, and the client laid every pallet in
                # the hall out at two in the afternoon. Only a hand's state rides
                # the payload (`rolled_hand`); the verbs read the effective one:
                # a castle pallet is rolled by day (sim/palletStow.ts), any other
                # mat lies as it was put down.
                if hand is not None:
                    hand = rolled = bool(hand)
                elif re.search(r"straw pallet", name, re.I):
                    if _night is None:
                        _night = bool(world_clock.household_night_now(conn))
                    rolled = not _night
                else:
                    rolled = False
            lit = None
            if _light_state.is_lightable(name, _outdoor):
                lit = bool(_lit_map.get(aid, False))
            out["assets"].append({
                "id": aid, "name": name or "",
                "kind": posture.furniture_kind(name) or "stand",
                "x": lx, "z": ly, "rolled": rolled, "rolled_hand": hand,
                "lit": lit, "blob": blob})
    except Exception:
        pass
    try:
        res = conn.execute(
            "MATCH (r:LocationNode {id: $rid})-[:CONNECTS_TO]->"
            "(o:LocationNode) WHERE o.type = 'Room' "
            "RETURN DISTINCT o.id, o.name", {"rid": room_id})
        while res.has_next():
            oid, onm = res.get_next()
            out["doors"].append({"room_id": oid, "room_name": onm or ""})
    except Exception:
        pass
    return out


def _bill_walk(conn, pid, walked):
    """/api/pose's exact arithmetic: one minute per 5 m, carry-over metres
    riding on the pose so short hops are never lost to rounding."""
    prior = pose_store.get_pose(conn, pid) or {}
    carry = float(prior.get("walk_carry_m") or 0.0) + max(0.0, walked or 0.0)
    minutes = min(60, int(carry // 5))
    return minutes, carry - minutes * 5


def _pose_maps(M, sess=None):
    """(poses, stances) for the conversation at hand — the sess's own when
    an NPC scene acts, main's globals for the player's."""
    if sess is not None:
        return sess.poses, sess.stances
    return M.parley_poses, M.parley_stances


def _finish(conn, M, act, narration, history_line, minutes, in_parley,
            pose=None, door=None, provoked=False, roll=None):
    """The shared tail: bill the clock, shape the payload."""
    date_s = time_s = None
    events = []
    try:
        if minutes > 0 and in_parley:
            M.advance_time(conn, minutes)
        elif minutes > 0:
            import tick_engine
            tick = tick_engine.post_tick(
                tick_engine.TickRequest(minutes=minutes, skip_idle=True))
            date_s, time_s = tick.get("date"), tick.get("time")
            events = list(tick.get("events") or [])
    except Exception as _tx:
        print(f"[act] clock skipped: {_tx}")
    return {"ok": True, "refused": False, "act": act,
            "narration": narration, "history_line": history_line,
            "minutes": minutes, "roll": roll, "pose": pose, "door": door,
            "overheard": None, "provoked": provoked,
            "events": events, "date": date_s, "time": time_s}


_LORD_NOUNS_RE = re.compile(r"\blord's (bed|chair|bedchamber)\b", re.I)


def _is_chamber_female(conn, room_id=None, actor=None, target=None) -> bool:
    """Is the lord of this chamber a woman? The room's blob.owner_cids puts
    the lord first (household_generator: [lord_id] + extras). With no room
    to read, the acting player stands in. (bug inbox 10-29: a duchess
    settled onto "the lord's bed".)"""
    if conn is None:
        return False
    cid = None
    if room_id:
        try:
            res = conn.execute(
                "MATCH (r:LocationNode {id: $rid}) RETURN r.blob",
                {"rid": room_id})
            raw = res.get_next()[0] if res.has_next() else None
            blob = _json.loads(raw) if isinstance(raw, str) and raw else {}
            owners = (blob or {}).get("owner_cids") or []
            cid = owners[0] if owners else None
        except Exception:
            cid = None
    if not cid and isinstance(actor, dict):
        cid = actor.get("id")
    if not cid:
        return False
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $cid}) RETURN c.gender", {"cid": cid})
        g = res.get_next()[0] if res.has_next() else ""
    except Exception:
        return False
    return str(g or "").strip().lower().startswith("f")


def _presentation_name(conn, name: str, room_id: str | None = None,
                       actor: dict | None = None, target: dict | None = None) -> str:
    """Format furniture or room name for presentation.
    When the name is 'Lord's Bed', 'Lord's Chair', or 'Lord's Bedchamber'
    (case-insensitive) and the ruler who owns that chamber (or, if the owner
    is not at hand, the player) is a woman, display 'Lady's Bed' / 'lady's bed',
    'Lady's Chair' / 'lady's chair', or 'Lady's Bedchamber' / 'lady's bedchamber'.
    """
    if not name or not _LORD_NOUNS_RE.search(name):
        return name
    if not _is_chamber_female(conn, room_id=room_id, actor=actor, target=target):
        return name

    def _repl(m):
        w = m.group(0)
        return "Lady's" if w[0].isupper() else "lady's"

    return re.sub(r"\blord's\b", _repl, name, flags=re.I)


def _seat_refusal(conn, claim, name, viewer_id=None, room_id=None, actor=None):
    """A taken seat, said in fiction. Same voice as the mat's "It is rolled and
    corded" — HTTP 200, a line of prose, never an error code.

    The occupant is named only as the VIEWER knows them, so a refusal cannot
    hand out a name the player has not earned."""
    disp_name = _presentation_name(conn, name, room_id=room_id, actor=actor)
    n = (disp_name or "it").lower()
    if claim.get("reason") == "full":
        # Capacity-honest: a bed holds two, a bench three.
        places = len(posture.slots_for(name or ""))
        if places == 2:
            return f"Both places on the {n} are taken."
        return f"The {n} is full — {places or 'several'} already crowd it."
    who = None
    occ = claim.get("occupant")
    if occ and viewer_id:
        # A shape in the player's dark room is nobody he can name, however
        # well he knows her by day (code review B7) — and SIGHT, not identity
        # (doors WP4): knowing her voice does not tell him which chair it
        # came from.
        try:
            _M = _main_module()
            if _M is not None and _M.sight_masked(viewer_id, occ):
                return "Someone has it already."
        except Exception:
            pass
        try:
            from db import door_locks
            who = door_locks._shown_name(conn, viewer_id, occ)
        except Exception:
            who = None
    if who:
        return f"{who} has it. You would be sitting in their lap."
    return "Someone has it already."


def held_first(conn, cid, assets):
    """The room's assets with the furnishing `cid` is already bound to FIRST.

    act_match.resolve_asset breaks a tie by list order, and a room's assets
    arrive in no particular order. So a soul lying on the second of two beds
    who restated "[lie on the bed]" was re-resolved onto the FIRST bed and
    walked across the room to lie down again (playtest 2026-09-26). Put her
    own bed first and a tie keeps her where she is; a phrase that truly names
    another furnishing still out-scores it."""
    lst = list(assets or [])
    try:
        from db import drama_engine as _de_hf
        rec = pose_book.get(conn, cid, _de_hf.now_abs(conn))
    except Exception:
        rec = None
    base, _s = pose_book.split_slot((rec or {}).get("station"))
    if not base:
        return lst
    return ([a for a in lst if a.get("id") == base]
            + [a for a in lst if a.get("id") != base])


def _already_posed(conn, M, act, rec, nm, in_parley, room_id=None, actor=None, target=None):
    """A restated posture: the body already holds exactly this. Nothing moves,
    nothing is billed, nobody in the room is told it again - the model writes
    [lie on the bed] every turn while abed, and each used to be a fresh deed
    line and a fresh claim. The pose rides back so the client can confirm the
    place (it is the same place)."""
    base, slot = pose_book.split_slot((rec or {}).get("station"))
    disp_nm = _presentation_name(conn, nm, room_id=room_id, actor=actor, target=target)
    phrase = posture.state_for_act(act, disp_nm or None)["phrase"]
    res = _finish(conn, M, act, f"You are already {phrase}.", None, 0,
                  in_parley,
                  pose={"asset_id": base, "asset_name": nm, "verb": act,
                        "station_id": (rec or {}).get("station"),
                        "slot": slot,
                        "kind": posture.ACT_STANCES.get(act),
                        "manner": (rec or {}).get("manner"),
                        "noop": True})
    res["note"] = "already_posed"
    return res


def perform_act(conn, actor, act, target=None, door=None, in_parley=False,
                source="click", sess=None, x=None, z=None, walked=0.0,
                slot=None, bind_check=True, bill=True, ground=None, item=None,
                manner=None, before=None):
    """THE primitive. `actor` = character dict (id/name/roles); `target` =
    {"id","name","x","z"} asset dict or None; `door` = {"room_id",
    "room_name"} for door verbs. Returns the act payload:
    {ok, refused, act, narration, minutes, roll, pose, door, provoked,
     history_line} — or a refusal with the same shape.

    THE BIND GATE (db/bind_gate). A posture verb by a soul in a lasting
    two-body hold is put to the approved bind table first: `blocked` refuses
    here, before the ledger; an ASTRIDE sit (intimate, the partner lying)
    claims nothing and is enacted by bind_gate.astride; everything else
    runs as ever and, once it has landed, bind_gate.after enacts both / solo
    / ends — the outcome rides the result as `bind` (its `deeds` and
    `lines` are the caller's to put in the turn and the record).
    `bind_check=False` is for the bind's OWN moves (the handshake's bed, a
    partner brought along); `bill=False` bills no minutes (a partner's move
    rides the mover's).

    `ground` ("ground" | "floor"): a sit, kneel or lie taken ON the bare
    ground or floor (db/deed_menu's ground station) — no furnishing, a floor
    hold carrying the noun (pose_book.hold_floor).

    `item` (Living Inn H): the cup or bite a `drink` / `eat` asks for — see
    _act_consume. Ignored by every other verb."""
    M = _main_module()
    is_player = "Player" in (actor.get("roles") or [])
    pid = actor["id"]
    who = actor.get("name") or "Someone"

    if act in _DOOR_ACTS:
        if door is None:
            return _refuse(act, "There is no such door here.")
        return _act_door(conn, M, actor, act, door, in_parley=in_parley,
                         source=source, bill=bill)

    if act == "listen_door":
        if door is None:
            return _refuse(act, "There is no such door here.")
        return _act_listen(conn, M, actor, door, in_parley=in_parley)

    if act in ("lay_mat", "roll_mat"):
        if target is None:
            return _refuse(act, "There is no bedroll here to speak of.")
        return _act_mat(conn, M, actor, act, target, in_parley=in_parley)

    if act in _LIGHT_ACTS:
        if target is None:
            return _refuse(act, "There is no light here to speak of.")
        return _act_light(conn, M, actor, act, target, in_parley=in_parley)

    if act in _CONSUME_ACTS:
        return _act_consume(conn, M, actor, act, in_parley=in_parley,
                            item=item)

    # The wild's four, before any furnishing check (see _WILD_ACTS).
    if act in _WILD_ACTS:
        return _act_wild(conn, M, actor, act, in_parley=in_parley)

    # The cradle's four. `target` here is the CHARACTER dict post_act built
    # ({"id": <cid>}) — the only verbs in this file that take a soul.
    if act in _INFANT_ACTS:
        return _act_infant(conn, M, actor, act, (target or {}).get("id"),
                           in_parley=in_parley, before_id=before)

    if act not in _ACT_MINUTES:
        return _refuse(act, "Nothing comes of it.")

    if ground not in pose_book.GROUND_NOUNS or target is not None             or act not in _POSE_LINES_GROUND:
        ground = None
    lines = _POSE_LINES[act]
    if ground:
        lines = _POSE_LINES_GROUND[act]
    elif target is None and act in _POSE_LINES_BARE:
        lines = _POSE_LINES_BARE[act]
    elif target is None and act != "stand":
        return _refuse(act, "There is nothing here that serves.")
    # THE MANNER OF A KNEEL (pose_book.KNEEL_MANNERS): plain, in prayer, or in
    # homage (`before` = the name of whoever she kneels before, if anyone).
    manner = manner if act == "kneel" and manner in pose_book.KNEEL_MANNERS \
        else None
    if manner:
        _ml = _KNEEL_MANNER_LINES[manner]
        lines = (_ml["at"] if target is not None
                 else (_ml.get("before") if before else None) or _ml["bare"])
        lines = tuple(ln.replace("{b}", str(before or "")) for ln in lines)

    # A rolled mat serves nobody (The Stage M6): spread it first.
    if act == "lie" and target is not None and target.get("rolled") is True:
        return _refuse(act, "It is rolled and corded. Spread it first.")
    if act == "lie" and is_player:
        try:
            import infant_api as _ia_lie
            _ia_lie.settle_player_carried_if_needed(conn, pid, "sleep", _get_locations() or {})
        except Exception:
            pass
    nm = (target or {}).get("name") or ""
    if ground:
        nm = ground

    # THE BIND GATE, BEFORE THE LEDGER (see the docstring).
    _bind_plan = None
    if bind_check and act not in GESTURE_ACTS:
        from db import bind_gate as _bg
        from db import bind_rules as _br
        _bind_plan = _bg.pre(conn, pid, act, target)
        if _bind_plan and _bind_plan["effect"] == "blocked":
            _rb = _refuse(act, _br.blocked_line(_bind_plan["verb"]))
            _rb["note"] = "bind_blocked"
            return _rb
        # ...and the lap a sit onto the partner's own full seat makes
        # (bind_rules.PAIR_POSES seat_full, rev_bed R12(3)): no claim either.
        if _bind_plan and (_bind_plan["variant"] == "astride" or (
                _bind_plan["variant"] in _br.LAP_VARIANTS
                and _bind_plan.get("by") == "partner")):
            return _bg.astride(conn, actor, _bind_plan)
        # A sit BESIDE her on her bench or bed takes the place next to her,
        # never the first free one (bind_gate.plan's `slot`, BA2 blocker 3).
        if _bind_plan and slot is None and _bind_plan.get("slot"):
            slot = _bind_plan["slot"]

    # THE LEDGER, BEFORE THE PROSE. A seat already taken refuses in fiction,
    # and it has to refuse here — narration is composed on the next line, and
    # describing a body onto a bench it never reached is precisely the class
    # of lie rule 1c exists to prevent.
    _room_now = _get_locations().get(pid) if _get_locations else None
    _src = "bracket" if source == "bracket" else "act"
    _now = None
    _held = None
    if _room_now and act not in GESTURE_ACTS:
        from db import drama_engine as _de_now
        _now = _de_now.now_abs(conn)
        try:
            _rec = pose_book.get(conn, pid, _now)
        except Exception:
            _rec = None
        if _rec and _rec.get("room") == _room_now:
            _held = _rec
    # IT HOLDS (playtest 2026-09-26). A body already bound to THIS place in
    # THIS posture is not asked to take it again: no claim, no deed line, no
    # minute billed. And a bracket that names her furnishing without a slot
    # ("[sit on the bed]" while she lies on its far half) keeps her half —
    # claim() would otherwise hand her the first free slot, the near half.
    _station = None
    if _held is not None:
        _hb, _hs = pose_book.split_slot(_held.get("station"))
        _tid = (target or {}).get("id")
        _same_place = ((_tid is None and _hb is None)
                       or (_tid is not None and _tid == _hb
                           and (slot is None or slot == _hs)))
        _held_stance = ((posture.ACT_STANCES.get(_held.get("verb"))
                         if _held.get("verb")
                         else posture.furniture_kind(_held.get("name")))
                        or "stand")
        # A kneel in ANOTHER manner (praying where she knelt plainly) is a
        # change of hands, not a restatement: it re-books the same place,
        # with no stand between.
        if _same_place and posture.ACT_STANCES.get(act) == _held_stance \
                and (act != "kneel" or _held.get("manner") == manner):
            return _already_posed(conn, M, act, _held,
                                  nm or (_held.get("name") or ""), in_parley,
                                  room_id=_room_now, actor=actor, target=target)
        if _tid is not None and _tid == _hb and slot is None and _hs:
            slot = _hs
    if act == "stand" or (act == "kneel" and target is None) or ground:
        # On her own two feet (or knees) BY CHOICE: a floor hold, not a bare
        # release — released, the next room read sat her straight back down
        # on her schedule's bench (pose_book.hold_floor). On the bare ground
        # or floor the hold carries the noun.
        if _room_now and _now is not None:
            pose_book.hold_floor(conn, pid, _room_now, act, _now, src=_src,
                                 ground=ground, manner=manner)
        elif act == "stand":
            pose_book.release(conn, pid)
    elif act not in GESTURE_ACTS and target is not None and _room_now:
        _assets = affordances_for(conn, _room_now)["assets"]
        # Bound ELSEWHERE: the claim below replaces that binding (the book
        # keeps one record per soul, and claim reports it as `moved_from`) —
        # a deliberate move, narrated. Not released first: a claim that is
        # refused (the seat is taken) must leave her where she was.
        _c = pose_book.claim(conn, pid, _room_now, target, act, _now,
                             slot=slot, assets=_assets, src=_src,
                             manner=manner)
        if not _c["ok"]:
            return _refuse(act, _seat_refusal(conn, _c, nm, pid,
                                              room_id=_room_now, actor=actor))
        _station = _c.get("station")
    if act in ("sit", "lie", "kneel") and is_player:
        # The lord sat down: the walk-together he accepted is over, though
        # hold_hands survives a seat (bind_rules) - cleared once, here, where
        # every posture act (stations included) lands (review Neon 6 / Carbon 5).
        try:
            from db import idle_engine as _ie_pw
            _ie_pw.clear_player_walk()
        except Exception as _epw:
            print(f"[act] player walk clear skipped: {_epw}")
    if act in ("sit", "lie", "kneel") and not is_player and _now is not None:
        # A DELIBERATE SIT ENDS A FOLLOW AND A LEAD (body authority, plan
        # REVISION 1 q1): she sat down, she has stopped following - or the
        # tail is dropped, else her booked seat sticks while she is walked
        # off it. An ABREAST (arm) walk is bind_gate's: it ends it, aloud.
        try:
            from db import idle_engine as _ie_f
            _nt = _ie_f._notes.get(pid) or {}
            _fl = _nt.get("follow")
            if _fl and not _fl.get("abreast"):
                _ie_f._end_follow(conn, pid, _now, note="I sat down.")
            if _nt.get("lead"):
                _ie_f._end_lead(conn, pid, _now, note="I sat down.")
        except Exception as _ef:
            print(f"[act] follow end on sit skipped: {_ef}")
    disp_nm =_presentation_name(conn, nm, room_id=_room_now, actor=actor, target=target)
    narration = lines[0].format(n=disp_nm.lower())
    _poss = _poss_for(conn, actor, pid) if "{poss}" in lines[1] else "their"
    history_line = "*" + lines[1].format(who=who, n=disp_nm.lower(), poss=_poss) + "*"

    minutes = _ACT_MINUTES[act]
    poses, stances = _pose_maps(M, sess)

    # A DELIBERATE POSTURE IS NEWER THAN ANY MOVE_TO. A stale [approach] /
    # [withdraw] stance masks the book in the body lines (db/body_truth), so
    # a soul who then sat down would be told she still stood by the door.
    # Cleared in the conversation's own map and in the player-parley
    # globals, which a background scene's soul may still be listed in.
    if act not in GESTURE_ACTS:
        stances.pop(pid, None)
        try:
            if M is not None and stances is not M.parley_stances:
                M.parley_stances.pop(pid, None)
        except Exception:
            pass

    if act == "stand":
        poses.pop(pid, None)
        stances.pop(pid, None)
    elif act in GESTURE_ACTS:
        # A gesture holds nothing: no ledger row, no stance, no walk bill.
        pass
    else:
        poses[pid] = {"asset_id": (target or {}).get("id"),
                      "station_id": _station,
                      "asset_name": "" if ground else nm, "verb": act,
                      "ground": ground, "manner": manner}
        if is_player:
            try:
                prior = pose_store.get_pose(conn, pid) or {}
                walk_min, carry = _bill_walk(conn, pid, walked)
                minutes += walk_min
                room = _get_locations().get(pid) if _get_locations else None
                pose = {"kind": prior.get("kind") or "room",
                        "ref": room or prior.get("ref"),
                        "x": x if x is not None else (target or {}).get("x",
                             prior.get("x")),
                        "z": z if z is not None else (target or {}).get("z",
                             prior.get("z")),
                        "walk_carry_m": carry}
                pose_store.set_pose(conn, pid, pose)
            except Exception as _px:
                print(f"[act] pose write skipped: {_px}")

    # EVERYONE IN EYESHOT. The third-person beat has always been composed and
    # then handed only to the player's active parley — the bracket path threw
    # it away outright — so a servant standing three feet from you as you knelt
    # learned nothing, ever. This puts it in front of every soul who could see
    # it, through the in-process feed the next prompt already reads. No DB
    # writes: nothing is remembered here, so nothing can flood the 40-memory
    # prune, but they can speak to it on their very next turn.
    try:
        if _room_now and history_line:
            from db import eyeshot as _eye
            from db import drama_engine as _de_eye
            _now_abs = _de_eye.now_abs(conn)
            _locs = _get_locations() if _get_locations else {}
            _eye.tell_the_room(conn, M, _room_now, pid, who, history_line,
                               _locs, _now_abs)
            # The whitelist: the four poses worth an actual MEMORY (a
            # stranger's bed, a bent knee, a defied order, a bolted
            # chamber). Everything else stays tell-only — twenty sits
            # write zero MemoryNodes, and pose_probe pins that.
            _eye.remember_if_transgression(conn, M, _room_now, actor, act,
                                           _locs, _now_abs)
    except Exception as _ex:
        print(f"[act] eyeshot skipped: {_ex}")

    if act == "warm":
        try:
            import world_clock as _wc_w
            from db import affect as _aff_w, drama_engine as _de_w
            _w_abs = _now if _now is not None else _de_w.now_abs(conn)
            _w_d, _w_m = _wc_w.split_tick(_w_abs)
            if _w_d is None or _w_d.month in (10, 11, 12, 1, 2, 3) or _wc_w.is_night(_w_m, _w_d):
                _aff_w.comfort(conn, pid, "fire", now_min=_w_abs)
        except Exception as _wx:
            print(f"[act] warm comfort skipped: {_wx}")

    if not bill:
        minutes = 0
    _res = _finish(conn, M, act, narration, history_line, minutes,
                   in_parley,
                   # stand carries a pose marker too — the client resets the
                   # wisp's settle from it. `station_id` is the place the
                   # book actually booked, slot and all — the client claims
                   # exactly it (resolving the bare id always found `:a`).
                   pose={"asset_id": (target or {}).get("id"),
                         "asset_name": "" if ground else nm, "verb": act,
                         "station_id": _station,
                         "slot": pose_book.split_slot(_station)[1],
                         "kind": posture.ACT_STANCES.get(act),
                         # On the bare ground or floor: the client draws
                         # the body at floor height, claiming nothing.
                         "ground": ground,
                         # A kneel's hands: None | "pray" | "homage".
                         "manner": manner})
    if _bind_plan:
        try:
            from db import bind_gate as _bg2
            _res["bind"] = _bg2.after(
                conn, actor, _bind_plan, _res, target=target, sess=sess,
                in_parley=in_parley, player_id=pid if is_player else None)
        except Exception as _bx:
            print(f"[act] bind gate skipped: {_bx}")
    return _res


def consume(conn, cid, what, now_min, who=None, cups=1, line=None):
    """THE CUP AND THE BITE, mechanics only — the one door both mouths use:
    the player's act (perform_act -> _act_consume) and the NPC act lane
    (a `drink`/`eat` act in an NPC's turn, result kind "consume").

    Moves `cid`'s OWN sheet and nobody else's:
      drink -> needs.drink, one cup: the rolling tally, the ease fill (live
               bars only), and Tipsy at two / Drunk at four (three and six for
               a Drunkard) — the same count for the lord and for everyone.
      eat   -> needs.eat: hunger filled (live bars only); no card.

    Returns {"ok", "what", "cid", "cups", "trait", "hunger", "history_line"}.
    `history_line` is the witnessed beat in the act lane's voice when `who`
    (the actor's name as the room should read it) is given, else None. No
    clock, no narration to anyone — the caller bills and tells.

    `cups` (Living Inn H) is how many cups THIS drink counts for in the tally —
    a dram of strong drink is two; `line` the witness beat's template when it
    is not the stock "a cup of wine" ({who} is filled in). Both default to the
    old behaviour, so every NPC caller reads exactly as before.
    """
    out = {"ok": False, "what": what, "cid": cid, "cups": None,
           "trait": None, "hunger": None, "history_line": None}
    if what not in _CONSUME_ACTS or not cid:
        return out
    try:
        from db import needs as _needs_c
        if what == "drink":
            got = _needs_c.drink(conn, cid, int(now_min),
                                 cups=max(1, int(cups or 1)),
                                 source="drink_act")
            out["cups"] = int(got.get("cups") or 0)
            out["trait"] = got.get("trait")
            # needs.drink answers 0 cups only when it could not count at all
            # (no such soul, the schema would not come up).
            out["ok"] = out["cups"] > 0
        else:
            levels = _needs_c.eat(conn, cid, int(now_min))
            out["hunger"] = (levels or {}).get("hunger")
            # A soul whose bars are dark still ate; there was simply no bar
            # to fill. The deed happened.
            out["ok"] = True
    except Exception as _cx:
        print(f"[act] consume skipped for {cid}: {_cx}")
        return out
    if who:
        out["history_line"] = "*" + (line or _CONSUME_LINES[what][1]).format(
            who=who) + "*"
    print(f"[act] {what}: {who or cid}"
          + (f" cups={out['cups']}" if what == "drink" else "")
          + (f" -> {out['trait']}" if out.get("trait") else "")
          + (f" hunger={out['hunger']}" if out.get("hunger") is not None
             else ""))
    return out


def _act_consume(conn, M, actor, act, in_parley=False, item=None):
    """The player's (or any actor's) drink / eat through the act lane: the
    actor's own sheet moves (consume), the room in eyeshot is told, the
    minute is billed, and the payload names the drinker.

    IN A VENUE THE HOUSE ASKS ITS PRICE (Living Inn H, db/venue_menu): when the
    PLAYER stands in an inn or tavern, `item` names the cup or bite (a
    venue_menu key; None = the old chips' own default), the price is the
    house's — place, grade and the gentry mark — and it is paid into the
    keeper's till BEFORE the sheet moves. A purse that cannot meet it refuses
    with nothing moved and nothing filled. Outside a venue (the castle, the
    lord's own house, a camp) and for any non-player actor it is FREE and
    exactly as it ever was."""
    pid = actor["id"]
    who = actor.get("name") or "Someone"
    from db import drama_engine as _de_c
    _locs = _get_locations() if _get_locations else {}
    _room_now = (_locs or {}).get(pid)
    _now_c = _de_c.now_abs(conn)
    bill, drawn = None, None
    if "Player" in (actor.get("roles") or []):
        from db import venue_menu as _vm_c
        bill = _vm_c.order(conn, pid, _room_now, act, item, locations=_locs)
        if bill is not None and not bill.get("ok"):
            return _refuse(act, bill.get("reason") or "Nothing comes of it.")
    if bill is None:
        from db import keep_table as _kt_c, venue_menu as _vm_chk
        if _vm_chk.venue_here(conn, _room_now)[0] is None:
            if act == "eat":
                if not _kt_c.is_dining_room(conn, _room_now):
                    return _refuse(act, "There is no table laid here to eat at.")
                if _kt_c.table_state_of(conn, None, room_id=_room_now, now_min=_now_c).get("state") == "empty":
                    return _refuse(act, "The board is bare.")
            else:
                _it_s = str(item or "")
                _iid = _it_s if _it_s.startswith(("btl_", "item_")) else None
                _dk = "wine" if "wine" in _it_s.lower() else "ale"
                drawn = _kt_c.draw_drink(conn, pid, _room_now, kind=_dk, item_id=_iid, locations=_locs, check_fast=False)
                if not drawn.get("ok"):
                    return _refuse(act, drawn.get("reason") or "There is nothing to drink here.")
    got = consume(conn, pid, act, _now_c, who=who,
                  cups=(bill["cups"] if bill else (drawn.get("cups") if drawn else 1)),
                  line=bill["lines"][1] if bill else None)
    if not got.get("ok"):
        if bill:
            _vm_c.refund(conn, pid, bill)
        return _refuse(act, "Nothing comes of it.")
    try:
        from db import keep_table as _kt_meal
        _wits = [c for c, r in (_locs or {}).items() if _room_now and r == _room_now and c != pid]
        if act == "eat": _kt_meal.record_meal(conn, pid, _room_now, now_min=_now_c, witnesses=_wits)
        elif act == "drink": _kt_meal._note_fast(conn, pid, got, now_min=_now_c, reason="drank_while_fasting", witnesses=_wits)
    except Exception as _kmx: print(f"[act] fast check skipped: {_kmx}")
    narration = _CONSUME_LINES[act][0]
    if bill:
        narration = f"{bill['lines'][0]} The house takes {bill['price_text']}."
    history_line = got["history_line"]
    try:
        if _room_now and history_line:
            from db import eyeshot as _eye
            _eye.tell_the_room(conn, M, _room_now, pid, who, history_line,
                               _locs, _de_c.now_abs(conn))
    except Exception as _ex:
        print(f"[act] eyeshot skipped: {_ex}")
    res = _finish(conn, M, act, narration, history_line, _ACT_MINUTES[act],
                  in_parley)
    res["consumed"] = {"cid": pid, "what": act, "cups": got.get("cups"),
                       "trait": got.get("trait"), "hunger": got.get("hunger")}
    if bill:
        # What the house took, for the client: the key, the unit price, the
        # coin that moved (pence) and its text, the sign over the door.
        res["consumed"].update({
            "item": bill["key"], "price": bill["price"], "paid": bill["paid"],
            "price_text": bill["price_text"], "venue": bill["venue"],
            "gentry": bill["gentry"]})
    return res


def _act_wild(conn, M, actor, act, in_parley=False):
    """Forage, fish, walk, sit by the water (Open Country phase 6): the lord's own
    deeds in a wild place, decided and applied by db/wild_menu.

    plan() refuses in fiction (the menu does not offer the act here now: no wild
    place, no water, too dark) with nothing moved and no minute billed. Otherwise
    the minutes (wild_menu.MINUTES) are billed through _finish like every other
    act, and THEN the effects land -- the items minted, the bars filled, a shared
    walk remembered -- so a bar filled by a walk is not drained by the walk's own
    minutes. The room in eyeshot is told the plain third-person beat. Only the
    PLAYER may take these: an NPC's act lane has no such verbs.

    The payload carries `wild` = {act, place, season, outcome, band, found:
    [{item_id, good_key, name}], companions: [{cid, name}], needs: {ease?, social?}}
    and `roll` for a forage or a fish."""
    if "Player" not in (actor.get("roles") or []):
        return _refuse(act, "Nothing comes of it.")
    from db import drama_engine as _de_w
    from db import wild_menu as _wm
    pid = actor["id"]
    who = actor.get("name") or "Someone"
    _locs = _get_locations() if _get_locations else {}
    parley = set(getattr(M, "active_parley_members", set()) or set())
    plan = _wm.plan(conn, pid, who, act, _locs, parley=parley)
    if not plan.get("ok"):
        return _refuse(act, plan.get("reason") or "Nothing comes of it.")
    # G#34: wild acts move the lord off whatever hold or booked posture he held
    # (non-walking holds end as on any move; walking holds keep walking).
    _bind_w = None
    try:
        from db import bind_gate as _bg_w
        _bind_w = _bg_w.moved(conn, actor, "walk",
                              now_min=_de_w.now_abs(conn), player_id=pid)
    except Exception as _bwx:
        print(f"[act] wild bind release skipped: {_bwx}")
    try:
        pose_book.release(conn, pid)
        _poses_w, _stances_w = _pose_maps(M, None)
        _poses_w.pop(pid, None)
        _stances_w.pop(pid, None)
    except Exception as _pwx:
        print(f"[act] wild pose release skipped: {_pwx}")
    roll = None
    if plan.get("roll"):
        roll = {k: plan["roll"].get(k)
                for k in ("ctype", "tier", "roll", "mod", "dc", "band")}
    res = _finish(conn, M, act, plan["narration"], plan["history_line"],
                  plan["minutes"], in_parley, roll=roll)
    if _bind_w:
        res["bind"] = _bind_w
    _now_w = _de_w.now_abs(conn)
    try:
        res["wild"] = _wm.apply(conn, plan, _now_w)
    except Exception as _wx:
        print(f"[act] wild effects skipped: {_wx}")
        res["wild"] = None
    if act == _wm.MOONLIT_RITE_ACT and isinstance(res.get("wild"), dict) and res["wild"].get("band") in ("success", "partial_success"):
        try:
            from db import witch_social as _ws_w
            res["wild"]["awakening"] = _ws_w.check_solitary_awakening(
                conn, pid, room_id=plan.get("room") or "", now_min=_now_w)
        except Exception as _awx:
            print(f"[act] solitary awakening skipped: {_awx}")
    try:
        _room_now = plan.get("room")
        if _room_now and plan.get("history_line"):
            from db import eyeshot as _eye
            _eye.tell_the_room(conn, M, _room_now, pid, who,
                               plan["history_line"], _locs, _de_w.now_abs(conn))
    except Exception as _ex:
        print(f"[act] eyeshot skipped: {_ex}")
    return res


# A toast is a breath, like a cup. It is NOT in _ACT_MINUTES: that table gates
# the posture verbs, and a toast claims no place and writes no stance.
_TOAST_MINUTES = 1


def toast(conn, actor, company_cids, in_parley=True, locations=None):
    """THE TOAST (Living Inn H): the lord stands the company in his talk and
    party who are in his room a cup of ale each, at a venue
    (db/venue_menu.toast: ONE payment to the till, every drinker drinks through
    needs.drink, a small social fill through needs.fill). Refused cleanly —
    nothing moved — outside a venue, with nobody to drink with, or with a
    purse too short.

    Returns the act payload shape (so it rides a turn's `act` like the cup
    does) plus `toast` = {ok, venue, item, n, price, paid, price_text, social,
    gentry, drinkers: [{cid, cups, trait, you}]} and `consumed` = the lord's
    own cup, in the cup's shape."""
    M = _main_module()
    pid = actor["id"]
    who = actor.get("name") or "Someone"
    from db import drama_engine as _de_t
    from db import venue_menu as _vm_t
    locs = locations if locations is not None else (
        _get_locations() if _get_locations else {})
    room = (locs or {}).get(pid)
    now = _de_t.now_abs(conn)
    got = _vm_t.toast(conn, pid, room, company_cids, now, locations=locs)
    if not got.get("ok"):
        return _refuse("toast", got.get("reason") or "Nothing comes of it.")
    narration = (f"You raise a cup and stand the company a round of ale. "
                 f"The house takes {got['price_text']}.")
    history_line = f"*{who} raises a cup and stands the company a round of ale.*"
    try:
        if room:
            from db import eyeshot as _eye_t
            _eye_t.tell_the_room(conn, M, room, pid, who, history_line, locs,
                                 now)
    except Exception as _ex:
        print(f"[act] eyeshot skipped: {_ex}")
    res = _finish(conn, M, "toast", narration, history_line, _TOAST_MINUTES,
                  in_parley)
    res["toast"] = got
    mine = next((d for d in got["drinkers"] if d["you"]), None)
    if mine:
        res["consumed"] = {"cid": pid, "what": "drink", "cups": mine["cups"],
                           "trait": mine["trait"], "hunger": None,
                           "item": got["item"], "price": got["price"],
                           "paid": got["paid"], "price_text": got["price_text"],
                           "venue": got["venue"], "gentry": got["gentry"]}
    return res


# The four fastening verbs, and their verdicts from _turn_door.
_FASTEN_ACTS = ("lock_door", "unlock_door", "bolt_door", "unbolt_door")
_TURNED, _ALREADY = "turned", "already"


def _room_barrable_from_outside(conn, other_id, locations=None):
    """A far-side door may be room-barred when NO LIVING SOUL stands in the
    room beyond, and never against the gaol.

    bed-council BC (B4.1 + R9, user 12-02: "The room mustn't magically unbar
    at the end of a fade to black"): the old rule refused every private
    chamber (NEVER_OPEN / owner_cids), so a solar with two inner chambers
    barred one door of three and the page walked in through a side door. The
    guard it stood for is kept by OCCUPANCY instead: a bar the player throws
    from his side never shuts a soul into a dead-end garderobe or closet (a
    chamber with someone in it is left unbarred, and _act_door names it); an
    EMPTY chamber reached only through his room can shut nobody in. The bar
    is a room bar, drawn when he leaves (door_state.lift_room_bars /
    lift_orphan_bars), so no owner is kept out past his stay."""
    from db import door_locks
    g = door_locks._geo(conn, other_id) or {}
    if (g.get("role") or "") in door_locks.GAOL_ROLES:
        return False
    return not _souls_inside(conn, other_id, locations)


def _souls_inside(conn, room_id, locations=None):
    """The LIVING souls standing in `room_id` (the live locations map; the
    LOCATED_IN edge only when no map is to hand, as door_locks does)."""
    if locations is None and _get_locations:
        try:
            locations = _get_locations()
        except Exception:
            locations = None
    if locations:
        cids = [c for c, r in locations.items() if r == room_id and c]
    else:
        try:
            res = conn.execute(
                "MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode {id: $r}) "
                "RETURN c.id", {"r": room_id})
            cids = []
            while res.has_next():
                cids.append(res.get_next()[0])
        except Exception:
            cids = []
    if not cids:
        return []
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND coalesce(c.is_dead, false) = false RETURN c.id",
            {"ids": cids})
        alive = []
        while res.has_next():
            alive.append(res.get_next()[0])
        return alive
    except Exception:
        return cids


def player_may_room_bar(conn, my_room, other_id, locations=None):
    """True when the PLAYER standing in `my_room` may bar the door to
    `other_id` - by its own bar, or as a room bar (the far side, from a
    barrable room, never against a room with a soul in it or the gaol -
    _room_barrable_from_outside, changed with it, BC R9): the same law
    _act_door's room_bar applies, for the door payload's can_bar (Carbon
    review 11-15: in a room whose every bar hangs on the far side, the menu
    never offered the bar the act would have thrown)."""
    from db import door_locks
    try:
        side = door_locks.bar_side(conn, my_room, other_id)
        if side is None:
            return False
        if side == my_room:
            return True
        role = (door_locks._geo(conn, my_room) or {}).get("role") or ""
        if role in (door_locks.NO_BAR_ROLES | door_locks.GAOL_ROLES):
            return False
        return _room_barrable_from_outside(conn, other_id, locations)
    except Exception:
        return False


def _turn_door(conn, act, pid, my_room, to_id, now_min, is_player,
               room_bar=False, locations=None):
    """One fastening verb on ONE door of `my_room`, under the door law:
    returns _TURNED (it moved), _ALREADY (it was already so), or a refusal
    sentence (the law forbids this hand at this door). Used for the door the
    verb named and, with the same law, for every other door of the room.

    `room_bar` (the PLAYER's bar-all from inside a barrable room): a door whose
    bar hangs on the FAR side is barred from this side too, as a room bar
    (door_state.lift_room_bars draws it when he leaves) - except against a
    room with a living soul in it, or the gaol (_room_barrable_from_outside,
    BC R9)."""
    from db import door_locks
    from db import door_state as overlay

    iron = door_locks.has_lock(conn, my_room, to_id)
    if act in ("lock_door", "unlock_door"):
        if not iron:
            return ("There is no lock on this door — a latch and a bar at "
                    "most.")
        if not door_locks.holds_key(conn, pid, my_room, to_id):
            return "Iron, not habit. This door answers to a key you do not hold."
        engaged = door_locks.lock_engaged(conn, my_room, to_id)
        if act == "lock_door":
            if engaged:
                return _ALREADY
            entry = overlay.get(conn, my_room, to_id, now_min)
            # A door held wide is pulled to before the key will turn.
            if entry and entry.get("state") == "held_open":
                overlay.clear(conn, my_room, to_id)
            overlay.set_lock(conn, my_room, to_id, False, pid, now_min)
            return _TURNED
        if not engaged:
            return _ALREADY
        overlay.set_lock(conn, my_room, to_id, True, pid, now_min)
        return _TURNED

    entry = overlay.get(conn, my_room, to_id, now_min)
    if act == "bolt_door":
        # From the INSIDE only (door_locks.bar_side), by anyone standing
        # there: never bar people into their rooms from the corridor.
        side = door_locks.bar_side(conn, my_room, to_id)
        if side is None and iron:
            return "Iron, not habit. This door is kept by a key, not a bar."
        if side is None:
            return "No bar hangs on this door."
        if side != my_room and not (
                room_bar and _room_barrable_from_outside(conn, to_id,
                                                         locations)):
            return ("The bar hangs on the far side of this door — not "
                    "yours to draw from here.")
        if entry and entry.get("state") == "bolted":
            return _ALREADY
        # Barring a door that stands open closes it and bars it in one act:
        # set_state replaces any held_open / shut leaf on this door.
        overlay.set_state(conn, my_room, to_id, "bolted", pid, my_room,
                          now_min,
                          until=(None if is_player
                                 else overlay.next_dawn(now_min)),
                          room_bar=bool(room_bar and is_player
                                      and side != my_room))
        return _TURNED
    # unbolt_door
    if not entry or entry.get("state") != "bolted":
        return _ALREADY
    if entry.get("side") != overlay._room_key(conn, my_room):
        return "The bolt is on the other side."
    overlay.clear(conn, my_room, to_id)
    return _TURNED


_NUM_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven",
              "eight", "nine", "ten", "eleven", "twelve")


def _act_door(conn, M, actor, act, door, in_parley=False, source="click",
              bill=True):
    """Open / draw shut / bolt / unbolt / lock / unlock the door between the
    actor's room and `door["room_id"]`. Deterministic; refusals in fiction.

    THE DOOR LAW (doors epic WP2). A bar is thrown only from the room
    door_locks.bar_side names — the inside — by ANYONE standing there, owner
    or not; a gate (the gaol's iron) carries no bar at all, which is still
    the whole 'you cannot bolt a soul into the cells mid-chat' guard. An iron
    lock turns only for its key-holders (door_locks.key_holders), from
    either side; a locked door can also be barred. A bolt lives on the SIDE
    whose hand threw it.

    `bill=False` is the idle engine's path (W4.5: a private hour's bar,
    idle_engine._bar_private_room), as for _act_light: executed INSIDE the
    tick's pump, so billing the minute would run post_tick from within a
    tick; the pump owns the clock and the act costs none."""
    from db import door_locks
    from db import door_state as overlay
    from db import drama_engine as _de

    pid = actor["id"]
    who = actor.get("name") or "Someone"
    is_player = "Player" in (actor.get("roles") or [])
    my_room = _get_locations().get(pid) if _get_locations else None
    if not my_room:
        return _refuse(act, "You are nowhere a door answers from.")
    to_id = door["room_id"]
    to_name = (door.get("room_name") or "the room beyond").strip()
    disp_to_name = _presentation_name(conn, to_name, room_id=to_id, actor=actor)
    now_min = _de.now_abs(conn)
    locations = _get_locations() if _get_locations else {}

    iron = door_locks.has_lock(conn, my_room, to_id)
    engaged = iron and door_locks.lock_engaged(conn, my_room, to_id)
    keyed = iron and door_locks.holds_key(conn, pid, my_room, to_id)
    _IRON = ("Iron, not habit. This door answers to a key you do not "
             "hold.")

    entry = overlay.get(conn, my_room, to_id, now_min)
    my_key = overlay._room_key(conn, my_room)
    status = door_locks.door_status(conn, my_room, to_id, now_min,
                                    locations=locations)

    provoked = False
    also = []      # the room's OTHER doors this verb fastened or loosed
    unbarred = []  # doors a bar could not fasten, named (BC B4.1)
    if act in _FASTEN_ACTS:
        # ONE VERB, EVERY DOOR OF THE ROOM (user, 11-12: "my solar has about
        # 8 doors"): a lock or a bar, and their undoing, go round the whole
        # room under the same door law, door by door — the key only where it
        # is held, the bar only from the inside. A knock answered (source
        # "knock") opens the ONE door knocked at, never the rest.
        _g = door_locks._geo(conn, my_room) or {}
        room_bar = bool(is_player and source != "knock" and act == "bolt_door"
                        and (_g.get("role") or "") not in
                        (door_locks.NO_BAR_ROLES | door_locks.GAOL_ROLES))
        verdict = _turn_door(conn, act, pid, my_room, to_id, now_min,
                             is_player, room_bar=room_bar,
                             locations=locations)
        if verdict not in (_TURNED, _ALREADY):
            return _refuse(act, verdict)
        turned = [to_id] if verdict == _TURNED else []
        skipped = []
        if source != "knock":
            for other, _is_room, _lk in door_locks._room_exits(conn, my_room):
                if other == to_id:
                    continue
                try:
                    v = _turn_door(conn, act, pid, my_room, other, now_min,
                                   is_player, room_bar=room_bar,
                                   locations=locations)
                    if v == _TURNED:
                        turned.append(other)
                    elif v != _ALREADY:
                        skipped.append((other, v))
                except Exception as exc:
                    print(f"[doors] {act} skipped at {other}: {exc}")
        if act in ("bolt_door", "unbolt_door"):
            print(f"[doors] {act} in {my_room}: turned={turned} "
                  f"skipped={[(o, str(v)[:40]) for o, v in skipped]}")
        if not turned:
            return _refuse(act, {
                "lock_door": "It is already locked.",
                "unlock_door": "It is not locked.",
                "bolt_door": "The bolt is already home.",
                "unbolt_door": "No bolt is thrown here."}[act])
        n = len(turned)
        if n == 1 and turned[0] == to_id:
            narration, hist = {
                "lock_door": (f"You turn the key in the door to "
                              f"{disp_to_name}.",
                              f"*{who} locks the door to {disp_to_name}.*"),
                "unlock_door": (f"You turn the key, and the lock of the door "
                                f"to {disp_to_name} gives.",
                                f"*{who} unlocks the door to "
                                f"{disp_to_name}.*"),
                "bolt_door": ("You slide the bolt home.",
                              f"*{who} slides the bolt home.*"),
                "unbolt_door": ("You draw back the bolt.",
                                f"*{who} draws back the bolt.*")}[act]
        else:
            nw = _NUM_WORDS[n] if n < len(_NUM_WORDS) else str(n)
            doors_w = "door" if n == 1 else "doors"
            narration, hist = {
                "lock_door": (f"You go round the room with the key: {nw} "
                              f"{doors_w} locked.",
                              f"*{who} goes round the room locking the "
                              f"doors.*"),
                "unlock_door": (f"You go round the room with the key: {nw} "
                                f"{doors_w} unlocked.",
                                f"*{who} goes round the room unlocking the "
                                f"doors.*"),
                "bolt_door": (f"You go round the room sliding the bolts "
                              f"home: {nw} {doors_w} barred.",
                              f"*{who} goes round the room barring the "
                              f"doors.*"),
                "unbolt_door": (f"You go round the room drawing back the "
                                f"bolts: {nw} {doors_w} unbarred.",
                                f"*{who} goes round the room unbarring the "
                                f"doors.*")}[act]
        also = [o for o in turned if o != to_id]
        if act == "bolt_door" and skipped:
            # THE BAR NAMES ANY DOOR IT LEFT OPEN (BC B4.1, user 12-02): "You
            # slide the bolt home" over two side doors still unbarred is how
            # the page walked in on him. Each door the bar could not fasten is
            # named (the wire carries it too: door.unbarred).
            for o, why in skipped:
                _nm = ((door_locks._room_row(conn, o) or {}).get("name")
                       or "the room beyond")
                unbarred.append({"to_room_id": o, "why": str(why),
                                 "to_room_name": _presentation_name(
                                     conn, _nm, room_id=o, actor=actor)})
            _names = [u["to_room_name"] for u in unbarred]
            _list = (_names[0] if len(_names) == 1 else
                     ", ".join(_names[:-1]) + " and " + _names[-1])
            narration += (f" The door to {_list} stays unbarred."
                           if len(_names) == 1 else
                           f" The doors to {_list} stay unbarred.")
        if act == "bolt_door":
            # Everyone standing in the room heard the iron speak.
            try:
                from db import idle_engine as _ie_act
                for cid, rm in list(locations.items()):
                    if rm == my_room and cid != pid:
                        provoked = True
                        _nrow = conn.execute(
                            "MATCH (c:Character {id: $c}) RETURN c.name",
                            {"c": cid})
                        _cname = (_nrow.get_next()[0] if _nrow.has_next()
                                  else None) or "someone"
                        _ie_act._write_event_memory(
                            conn, cid,
                            f"{who} bolted the door of the room while "
                            f"{_cname} stood in it.", now_min)
            except Exception:
                pass

    elif act == "open_door" and engaged:
        # The key is turned against it. Walking through is a key-holder's
        # right (door_locks passes them), but OPENING it leaves it standing
        # unlocked — that must be a deliberate turn of the key, not a side
        # effect of a pull on the handle.
        if keyed:
            return _refuse(act, "It is locked. The key is yours to turn.")
        return _refuse(act, _IRON)

    elif act == "open_door":
        if entry and entry.get("state") == "bolted":
            if entry.get("side") != my_key:
                return _refuse(act, "It will not give — bolted from the "
                                    "far side.")
            overlay.clear(conn, my_room, to_id)
            overlay.set_state(conn, my_room, to_id, "held_open", pid,
                              my_room, now_min,
                              until=now_min + overlay.GRANT_MINUTES)
            narration = (f"You draw back the bolt and pull the door to "
                         f"{disp_to_name} open.")
            hist = f"*{who} draws the bolt and pulls the door open.*"
        else:
            allowed, narr, _ck = door_locks.door_state(
                conn, {"id": pid}, to_id, now_min, locations=locations,
                from_room=my_room)
            if not allowed:
                return _refuse(act, narr or "It is barred from within.")
            if status == "open":
                return _refuse(act, "It already stands open.")
            overlay.set_state(conn, my_room, to_id, "held_open", pid,
                              my_room, now_min,
                              until=now_min + overlay.GRANT_MINUTES)
            narration = f"You pull the door to {disp_to_name} open."
            hist = f"*{who} pulls the door to {disp_to_name} open.*"

    elif act == "close_door":
        if status in ("locked", "barred"):
            return _refuse(act, "It is already fast.")
        if status == "closed":
            return _refuse(act, "It already stands shut.")
        overlay.set_state(conn, my_room, to_id, "shut", pid, my_room,
                          now_min, until=overlay.next_dawn(now_min))
        narration = f"You draw the door to {disp_to_name} shut."
        hist = f"*{who} draws the door to {disp_to_name} shut.*"

    else:
        return _refuse(act, "Nothing comes of it.")

    def _door_now(other):
        st = door_locks.door_status(conn, my_room, other, now_min,
                                    locations=locations)
        b = overlay.get(conn, my_room, other, now_min)
        return {"to_room_id": other, "status": st,
                "bolted_by_you": bool(b and b.get("state") == "bolted"
                                      and b.get("side") == my_key
                                      and b.get("by") == pid)}

    door_out = _door_now(to_id)
    door_out["to_room_name"] = to_name
    # The room's other doors this verb moved: the client sets each leaf
    # from these at once, as it does the named door.
    door_out["also"] = [_door_now(o) for o in also]
    if unbarred:
        door_out["unbarred"] = unbarred
    # Going round the room costs the walk: a minute a pair of doors.
    minutes = max(1, (1 + len(also) + 1) // 2) if bill else 0
    return _finish(conn, M, act, narration, hist, minutes, in_parley,
                   door=door_out, provoked=provoked)


def _act_mat(conn, M, actor, act, target, in_parley=False):
    """Roll out / roll up a bed mat (The Stage M6). State lives on the
    AssetPoint's own blob — it dies with the asset at interior regen, which
    is exactly right. The valet's evening pallet-laying and this verb share
    the same truth."""
    import json as _json
    who = actor.get("name") or "Someone"
    nm = (target.get("name") or "the mat").lower()
    rolled = target.get("rolled")
    if act == "lay_mat" and rolled is False:
        return _refuse(act, "It is already spread.")
    if act == "roll_mat" and rolled is True:
        return _refuse(act, "It is already rolled and stowed.")
    try:
        res = conn.execute(
            "MATCH (a:LocationNode {id: $id}) RETURN a.blob",
            {"id": target["id"]})
        blob = {}
        if res.has_next():
            raw = res.get_next()[0]
            try:
                blob = _json.loads(raw) if isinstance(raw, str) and raw \
                    else (raw or {})
            except Exception:
                blob = {}
        blob["rolled"] = (act == "roll_mat")
        conn.execute("MATCH (a:LocationNode {id: $id}) SET a.blob = $b",
                     {"id": target["id"], "b": _json.dumps(blob)})
    except Exception as _mx:
        print(f"[act] mat state skipped: {_mx}")
        return _refuse(act, "Nothing comes of it.")
    if act == "lay_mat":
        narration = f"You spread the {nm} and smooth it flat."
        hist = f"*{who} rolls out the {nm}.*"
    else:
        narration = f"You roll the {nm} tight and cord it."
        hist = f"*{who} rolls up the {nm} and stows it.*"
    res = _finish(conn, M, act, narration, hist, 2, in_parley)
    # Target id of the pallet so parley staging can walk the lord to it (2026-10-08).
    res["target_id"] = target.get("id")
    return res


def _act_light(conn, M, actor, act, target, in_parley=False, bill=True):
    """Light or snuff a candle, sconce, torch or lamp.

    `_act_mat` is the template and the resemblance is not accidental: state
    rides the AssetPoint's own blob, so it dies with the asset at interior
    regeneration, which is exactly right for a candle.

    A KEPT FIRE IS NOT A LIGHT. A hearth is banked and tended, not pinched
    out by a visitor on their way past, and letting one be snuffed would put
    a whole hall in the dark on a whim with no way to relight it that the
    fiction supports.

    `bill=False` is the idle engine's path (WP-NPCLIGHT: a soul's own
    `light` / `snuff`, via db/lamplighter.npc_light). That hand is executed
    INSIDE the tick's pump, so billing the minute here would run post_tick
    from within a tick; the pump owns the clock and the act costs none.
    """
    from db import light_state
    who = actor.get("name") or "Someone"
    nm = (target.get("name") or "the light").lower()
    # The EFFECTIVE state, read through the fitting's room (room lighting):
    # the household schedule on the live clock plus any standing override.
    # The room also says whether this is out of doors, where a brazier is a
    # light and not a kept fire.
    try:
        _rid, lit, outdoor = light_state.asset_light_state(conn, target["id"])
    except Exception:
        _rid, lit, outdoor = None, None, False
    if light_state.is_kept_fire(target.get("name"), outdoor):
        return _refuse(act, "That is a kept fire, not a light to be pinched out.")
    if not light_state.is_lightable(target.get("name"), outdoor):
        return _refuse(act, "There is nothing there to light.")
    if lit is None:
        # No room found for it: the old dateless reading.
        lit = light_state.asset_lit(target.get("name"), target.get("blob"),
                                    night=world_clock.is_night_now(conn))
    if act == "light" and lit:
        return _refuse(act, "It is already burning.")
    if act == "snuff" and not lit:
        return _refuse(act, "It is already dark.")
    # A FLAME TO LIGHT IT WITH (room lighting, WP-INV): the lord lights a
    # fitting from one already burning in the room, from the light in his
    # hand, or with a strike of his tinderbox — else not at all. Snuffing
    # stays free. Only the PLAYER carries a tinderbox (db/light_kit.py), so
    # the rule is his; the strike is spent only once the flame has taken.
    need_strike = False
    flame_lines = []
    if act == "light" and "Player" in (actor.get("roles") or []):
        try:
            from db import light_kit
            _pid = actor.get("id")
            light_kit.ensure_light_kit(conn, _pid, events=flame_lines)
            if not light_kit.have_flame(conn, _pid, _rid, events=flame_lines):
                if not light_kit.can_strike(conn, _pid):
                    return _refuse(act, light_kit.LINE_NO_FLAME)
                need_strike = True
        except Exception as _fx:
            print(f"[act] flame check skipped: {_fx}")
            need_strike = False
    by = "player" if "Player" in (actor.get("roles") or []) \
        else (actor.get("id") or "player")
    if not light_state.set_asset_lit(conn, target["id"], act == "light",
                                     by=by):
        return _refuse(act, "Nothing comes of it.")
    if need_strike:
        try:
            from db import light_kit
            light_kit.strike(conn, actor.get("id"), events=flame_lines)
        except Exception as _sx:
            print(f"[act] tinderbox strike skipped: {_sx}")
    second, third = _LIGHT_LINES[act]
    res = _finish(conn, M, act, second.format(n=nm),
                  f"*{third.format(who=who, n=nm)}*", 1 if bill else 0,
                  in_parley)
    # Target id of the fitting so parley staging can walk the lord to it (2026-10-08).
    res["target_id"] = target.get("id")
    if flame_lines:
        res["events"] = flame_lines + list(res.get("events") or [])
    return res


def _fort_of_room(conn, room_id):
    try:
        res = conn.execute(
            "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode {id: $rid}) "
            "WHERE p.type = 'Fortification' RETURN p.id", {"rid": room_id})
        if res.has_next():
            return res.get_next()[0]
    except Exception:
        pass
    return None


def listen_texture(conn, room_id, now_min, locations, exclude_cid=None):
    """What an ear at the door of `room_id` can make out when the dice are
    kind: -> (cue_text, awake_occupants, talking). `cue_text` is the fixed
    texture phrase, or None when the room holds no one. Pure read; the player's
    _act_listen and an idle soul listening at a door (idle_engine) both use it.
    The ear learns WHETHER anyone is beyond the wood, never what they say
    (user 2026-09-28)."""
    from db import sneak_state
    from db import drama_engine as _de_lt
    hour = (now_min % 1440) // 60
    day_key = _de_lt.date_of_abs(now_min).isoformat()
    occupants = [m for m in sneak_state.roster_for_rooms(
        conn, locations, {room_id}) if m["cid"] != exclude_cid]
    awake = [m for m in occupants
             if not sneak_state._observer_state(m, hour, day_key)
             .get("asleep")]
    n = len(awake)
    if not occupants:
        return None, awake, False
    cue = ("the slow sounds of sleep" if not awake else
           "one body moving about its business" if n == 1 else
           "low voices, too careful to carry")
    return cue, awake, n >= 2


def _act_listen(conn, M, actor, door, in_parley=False):
    """An ear to the wood (The Stage M3) — the risky verb. Sneak dice; the
    bands walk from the room's true words (the dice already paid — no
    second carry roll) down to being CAUGHT with the full consequence
    machine. Refused with company watching: pressing an ear to a door
    mid-parley is nonsense, and ending the talk implicitly would be worse."""
    from db import door_locks, sneak_state, challenge
    from db import drama_engine as _de

    pid = actor["id"]
    who = actor.get("name") or "Someone"
    members = set(getattr(M, "active_parley_members", set()) or set())
    if any(c != pid for c in members):
        return _refuse("listen_door",
                       "Not with company watching. The talk would follow "
                       "your ear straight to the wood.")
    my_room = _get_locations().get(pid) if _get_locations else None
    if not my_room:
        return _refuse("listen_door", "You are nowhere a door answers from.")
    to_id = door["room_id"]
    to_name = (door.get("room_name") or "the room beyond").strip()
    now_min = _de.now_abs(conn)
    locations = _get_locations() if _get_locations else {}
    hour = (now_min % 1440) // 60
    day_key = _de.date_of_abs(now_min).isoformat()

    occupants = [m for m in sneak_state.roster_for_rooms(
        conn, locations, {to_id}) if m["cid"] != pid]
    states = {m["cid"]: sneak_state._observer_state(m, hour, day_key)
              for m in occupants}
    tier = ("hard" if any(s.get("on_watch") for s in states.values())
            else "average")

    listener = dict(actor)
    try:
        listener["visible_traits"] = list(
            sneak_state._traits_of(conn, pid))
    except Exception:
        pass
    roll = challenge.roll_challenge(
        conn, listener, None, "sneak", tier,
        ctx={"now_abs": now_min, "salt": f"listen|{to_id}", "apply": False})
    band = roll.get("band")

    opening = "You set your ear to the oak. "
    overheard = None
    provoked = False
    events = []

    awake = [m for m in occupants
             if not states.get(m["cid"], {}).get("asleep")]
    # The ear learns WHETHER anyone is beyond the wood, never what they say
    # (user 2026-09-28): listening was reduced to that one question, so no
    # band hands over overheard words any more.
    if band == "success":
        if occupants:
            texture, _aw, _tk = listen_texture(conn, to_id, now_min,
                                               locations, exclude_cid=pid)
            overheard = {"lines": [], "grade": "texture",
                         "through": to_name}
            narration = opening + f"Beyond the wood: {texture}."
        else:
            narration = (opening + "Nothing. The room beyond holds its "
                                   "breath, or holds no one.")
    elif band == "partial_success":
        cue = ("voices" if len(awake) >= 2 else
               "movement" if len(awake) == 1 else
               "sleep" if occupants else "silence")
        overheard = {"lines": [], "grade": "cue", "through": to_name}
        narration = opening + {
            "voices": "Voices — two at least — but the words stay theirs.",
            "movement": "Someone moves within. No more than that.",
            "sleep": "Only the long breath of sleep.",
            "silence": "Only silence.",
        }[cue]
    elif band == "partial_failure":
        for m in occupants:
            sneak_state._suspicion[(m["cid"], pid)] = now_min + 30
        narration = (opening + "…a chair scrapes just beyond the wood. "
                               "You step back, pulse loud.")
    else:  # full_failure — caught
        observer = None
        if awake:
            observer = awake[0]
        else:
            near_rooms = ({my_room}
                          | set(sneak_state._adjacent_rooms(conn, my_room))
                          - {to_id})
            for m in sneak_state.roster_for_rooms(conn, locations,
                                                  near_rooms):
                if m["cid"] != pid and m["cid"] not in members:
                    observer = m
                    break
        if observer:
            provoked = True
            fort = _fort_of_room(conn, my_room)
            try:
                sneak_state.catch_sneaker(
                    conn, fort, pid, who, observer, my_room, now_min,
                    events, kind="listening")
            except Exception as _cx:
                print(f"[act] listen catch skipped: {_cx}")
            narration = (opening + "The latch moves under your cheek — "
                                   "the door opens, and you are seen.")
        else:
            narration = (opening + "A floorboard betrays you — but no one "
                                   "is near enough to care. Your nerve, "
                                   "though, is spent.")

    result = _finish(conn, M, "listen_door", narration, None, 5, in_parley,
                     door={"to_room_id": to_id, "to_room_name": to_name,
                           "status": door_locks.door_status(
                               conn, my_room, to_id, now_min,
                               locations=locations),
                           "bolted_by_you": False},
                     provoked=provoked,
                     roll={k: roll.get(k) for k in
                           ("ctype", "tier", "roll", "mod", "dc", "band")})
    result["overheard"] = overheard
    result["events"] = (result.get("events") or []) + events
    return result


def _refuse(act, narration):
    return {"ok": False, "refused": True, "act": act,
            "narration": narration, "history_line": None,
            "minutes": 0, "roll": None, "pose": None, "door": None,
            "overheard": None, "provoked": False, "events": [],
            "date": None, "time": None}


# --------------------------------------------------------------------------
# Payload builders
# --------------------------------------------------------------------------

# work used to map to ["stand"], so the menu on a cook's table said "Stand".
_VERBS_BY_KIND = {"seat": ["sit"], "rest": ["sit", "lie"], "warm": ["warm"],
                  "gaze": ["gaze"], "work": ["work"], "stand": ["stand"],
                  # The verb offered depends on whether it is burning, so the
                  # base list is empty and furniture_payload fills it — the
                  # same state-aware shape the bed mat already uses.
                  "light": []}


def furniture_payload(conn, room_id, player_id):
    """/api/room `furniture[]`: the room's furnishings with their verbs,
    live occupancy (who is posed at each) and ownership ('yours' = your
    assigned bed). The client composes its right-click menus from this."""
    aff = affordances_for(conn, room_id)
    M = _main_module()
    # Occupancy comes off the BOOK now. It used to be recomputed here by
    # scanning two stores that did not agree with each other — the persisted
    # player pose and one of the TWO parley dicts — which is why a soul who
    # sat during a background NPC scene occupied nothing at all on the wire.
    occupancy = {}
    try:
        from db import drama_engine as _de_occ
        _now = _de_occ.now_abs(conn)
        for aid, pairs in pose_book.occupants(conn, room_id, _now).items():
            occupancy.setdefault(aid, set()).update(c for c, _s in pairs)
    except Exception:
        pass
    # The old stores stay readable for one release, so a pose taken before
    # the book existed does not vanish from under someone mid-session.
    try:
        for cid, p in (M.parley_poses or {}).items():
            if p.get("asset_id"):
                occupancy.setdefault(p["asset_id"], set()).add(cid)
    except Exception:
        pass
    mine = set()
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $pid})-[:SLEEPS_AT]->(n:LocationNode) "
            "RETURN n.id", {"pid": player_id})
        while res.has_next():
            mine.add(res.get_next()[0])
    except Exception:
        pass
    # THE FAVOURITE'S BED (db/bed_favourite.py): the lord's own Lord's Bed - in
    # the room he SLEEPS_AT, ONE bed only - carries the women he may keep
    # beside him at night, for the client's "Keep beside you at night..." item.
    # (`yours` below compares an ASSET id with `mine`, a set of ROOM ids, so it
    # is no test of "his bed"; the room and the name are.) Absent when he has
    # no wife or concubine to choose from.
    consorts, lord_bed_id = None, None
    if room_id in mine:
        lord_bed_id = min((a["id"] for a in aff["assets"]
                           if (a.get("name") or "") == "Lord's Bed"),
                          default=None)
        if lord_bed_id is not None:
            try:
                from db import bed_favourite as _bf
                consorts = _bf.candidates(conn, player_id) or None
            except Exception as _bfx:
                print(f"[room] consorts skipped: {_bfx}")
    out = []
    for a in aff["assets"]:
        occ = []
        for cid in occupancy.get(a["id"], ()):
            if cid == player_id:
                occ.append({"id": cid, "name": "you"})
            else:
                try:
                    from db import door_locks as _dl
                    occ.append({"id": cid,
                                "name": _dl._shown_name(conn, player_id, cid)})
                except Exception:
                    occ.append({"id": cid, "name": "someone"})
        verbs = list(_VERBS_BY_KIND.get(a["kind"], ["stand"]))
        if a.get("rolled") is not None:
            verbs.append("roll_mat" if a["rolled"] is False else "lay_mat")
        if a.get("lit") is not None:
            verbs.append("snuff" if a["lit"] else "light")
        row = {"id": a["id"], "name": a["name"], "kind": a["kind"],
               "verbs": verbs,
               "occupied_by": occ,
               "yours": a["id"] in mine,
               # The client's clock decides an untouched pallet: hand-set only.
               "rolled": a.get("rolled_hand"),
               "lit": a.get("lit")}
        if consorts and a["id"] == lord_bed_id:
            row["consorts"] = consorts
        out.append(row)
    return out


def act_payload(result):
    """The wire shape of one act — chat's `act` key and /api/act's body
    share it (internal fields stripped)."""
    if not result:
        return None
    out = {k: result.get(k) for k in
           ("ok", "refused", "act", "narration", "minutes", "roll", "pose",
            "door", "overheard", "provoked", "target_id")}
    # The act's own event lines (the tinderbox struck, the candle that
    # guttered, the servant who saw) ride BOTH mouths: /api/act always sent
    # them beside this payload, and chat's `act` dropped them, so a light
    # set to a fitting by typed words in a parley lost its flame lines.
    out["events"] = list(result.get("events") or [])
    # The cup and the bite: WHOSE sheet moved, and what it came to.
    if result.get("consumed"):
        out["consumed"] = result["consumed"]
    # THE TOAST (Living Inn H): who drank, and what the round cost.
    if result.get("toast"):
        out["toast"] = result["toast"]
    # THE WILD'S FOUR (Open Country phase 6): what the forage, the fish, the
    # walk or the sit came to (db/wild_menu.apply).
    if result.get("wild"):
        out["wild"] = result["wild"]
    if result.get("display_message"):
        out["display_message"] = result["display_message"]
    if result.get("rock_station_id"):
        out["rock_station_id"] = result["rock_station_id"]
    # THE BIND GATE's outcome (db/bind_gate): the hold's churn this act
    # caused — a partner brought along, a new shape, or the hold ended.
    _b = result.get("bind")
    if _b:
        out["bind"] = {k: _b.get(k) for k in
                       ("verb", "change", "effect", "variant", "nature",
                        "partners", "lines", "pose_engaged", "pose_broken",
                        "moved")}
    return out


# --------------------------------------------------------------------------
# POST /api/act — the right-click mouth. Legal in BOTH modes; never 409s.
# --------------------------------------------------------------------------

# What a hand can still do in a PITCH-black room (the room lighting epic):
# find the light itself, a door, and the bed to lie down on. `dark` allows
# everything; only `pitch` blocks, and only OBJECT acts — rising to your
# feet, or a bow at nobody in particular, needs nothing found.
_PITCH_FREE_ACTS = _LIGHT_ACTS | _DOOR_ACTS | {"listen_door"}


def _pitch_blocks(M, pid, room, act, target):
    """True when the player's room is pitch black and this act needs to
    FIND something that is not a light, a door or a bed. Fails open."""
    if act in _PITCH_FREE_ACTS:
        return False
    if target is None and act not in _INFANT_ACTS:
        return False               # nothing to find (stand, a bare bow)
    if act in ("lie", "sit") and (target or {}).get("kind") == "rest":
        return False               # lying down, sleeping, resting on a bed
    try:
        view = M.player_dark_view(pid, room)
        return ((view or {}).get("light") or {}).get("level") == "pitch"
    except Exception:
        return False


@router.post("/api/act")
def post_act(req: ActRequest):
    M = _main_module()
    conn = _conn
    prow = conn.execute(
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id, c.name LIMIT 1")
    if not prow.has_next():
        return _refuse(req.act, "Nothing comes of it.")
    pid, pname = prow.get_next()
    player = {"id": pid, "name": pname, "roles": ["Player"]}

    room = _get_locations().get(pid) if _get_locations else None
    aff = affordances_for(conn, room)
    target = None
    slot = None
    # THE FLOOR: an explicit `ground`, or a target_id that names it ("floor"
    # / "ground"), for a sit / lie / kneel — no furnishing is looked up.
    ground = None
    _ground_asked = req.act in GROUND_VERBS and bool(
        req.ground or str(req.target_id or "").strip().lower().removeprefix(
            "the ") in pose_book.GROUND_NOUNS)
    if _ground_asked:
        ground = ground_for(conn, room, req.ground or req.target_id)
    elif req.act in _INFANT_ACTS:
        # A babe in arms is a Character, not an AssetPoint. Hand the id
        # through untouched — the asset lookup below would refuse it as
        # "not within your reach" — and let _act_infant do the validating.
        target = {"id": req.target_id} if req.target_id else None
    elif req.target_id:
        # The slot suffix used to be stripped and LOST — a click on a bench's
        # third seat, or the far side of a bed, booked whichever place the
        # ledger fancied. Captured now and honoured by pose_book.claim.
        _sm = re.search(r":([a-c])$", req.target_id)
        slot = _sm.group(1) if _sm else None
        base_id = re.sub(r":[a-c]$", "", req.target_id)
        target = next((a for a in aff["assets"] if a["id"] == base_id), None)
        if target is None:
            # AN INFANT IS NEVER THE TARGET OF ANY OTHER ACT. She already
            # cannot be — every other verb takes an AssetPoint and her id is
            # a Character's, so it lands here — but "it is not within your
            # reach" is the wrong refusal for a child two feet away, and it
            # would hide a real bug in whatever offered the verb.
            _babe = _soul_row(conn, req.target_id)
            _why = "It is not within your reach."
            if _babe is not None and is_infant(_babe.get("age")):
                _fem = str(_babe.get("gender") or "").upper().startswith("F")
                _subj, _obj = ("She", "her") if _fem else ("He", "him")
                _why = (f"{_subj} is a babe in arms; there is nothing of the "
                        f"kind to be done to {_obj}.")
            resp = _refuse(req.act, _why)
            return {**act_payload(resp), "events": [],
                    "in_parley": False}
    door = None
    if req.door_to:
        door = next((d for d in aff["doors"]
                     if d["room_id"] == req.door_to), None)
        if door is None:
            resp = _refuse(req.act, "There is no such door here.")
            return {**act_payload(resp), "events": [],
                    "in_parley": False}

    # PITCH BLACK (room lighting epic): with nothing at all to see by, a hand
    # finds only what needs no eyes — see _pitch_blocks.
    if _pitch_blocks(M, pid, room, req.act, target):
        resp = _refuse(req.act, getattr(M, "PITCH_BLACK_REFUSAL",
                                        "It is pitch black; you cannot find it."))
        return {**act_payload(resp), "events": [], "in_parley": False}

    in_parley = False
    try:
        mres = conn.execute("MATCH (g:GameState) RETURN g.current_mode")
        in_parley = (mres.get_next()[0] == "parley") if mres.has_next() \
            else False
    except Exception:
        pass

    _before = (homage_before_name(pid, req.before_id)
               if req.act == "kneel" and req.manner == "homage" and req.before_id
               else (req.before_id if req.act == "hand_to_nurse" else None))
    result = perform_act(conn, player, req.act, target=target, door=door,
                         in_parley=in_parley, source="click",
                         x=req.x, z=req.z, walked=req.walked, slot=slot,
                         ground=ground, item=req.item, manner=req.manner,
                         before=_before)

    # The deed enters the record: the transcript when a parley is open (the
    # souls in the talk saw it happen), the solo feed otherwise. The bind
    # gate's lines (a partner brought along, the hold ended) follow it.
    try:
        _lines = []
        if result.get("ok") and result.get("history_line"):
            _lines.append(result["history_line"])
        _lines += [ln for ln in ((result.get("bind") or {}).get("lines")
                                 or []) if ln and ln not in _lines]
        for _ln in _lines:
            M.session_history.append((pname, _ln))
            for cid in list(M.active_parley_members):
                if cid == pid:
                    continue
                M.witnessed_history.setdefault(cid, []).append((pname, _ln))
    except Exception as _hx:
        print(f"[act] history append skipped: {_hx}")

    date_s, time_s = result.get("date"), result.get("time")
    if not date_s:
        try:
            gres = conn.execute(
                "MATCH (g:GameState) RETURN g.current_date, g.current_time")
            if gres.has_next():
                gd, gt = gres.get_next()
                date_s = str(gd)
                time_s = f"{int(gt)//60:02d}:{int(gt)%60:02d}"
        except Exception:
            pass

    return {**act_payload(result),
            "events": result.get("events") or [],
            "current_date": date_s, "current_time": time_s,
            "in_parley": in_parley}
