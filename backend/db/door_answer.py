"""WHO ANSWERS A KNOCK, AND HOW (doors epic WP5, 2026-09-28).

The user's decisions:
  - "Knocking should either have the door get opened and a parley window
    begins, or a parley happens through the door, or a simple 'no answer',
    whether that means someone was in there or not."
  - "Occupant decides ... it shouldn't be about regard, simply because they
    don't know who is knocking ... The preference should be that any
    servant, like a page/maid should open first if they are present,
    otherwise everyone in the room is going to join a massive parley if they
    all get flagged."

So exactly ONE soul answers: a servant of the house first, then an owner of
the room, then anyone else; awake before asleep (a sleeper who answers was
woken by it). That one soul decides, in one structured call, among open /
through_door / silent — told who they are, where, the hour and what they are
about, and NOTHING about who knocks (no regard, no opinion, no relation: the
knocker is unknown). Every sentence of that call lives in db/door_words.py.

This module decides; main's /api/door/knock enacts (the door act, the grant,
the parley). Nothing here touches the parley globals.
"""
import json

from db import door_words

# THE SERVANTS WHO ANSWER A DOOR, in the order they go to it — the household
# catalog's role keys (household_generator.role_key_of). The page and the
# handmaid first: their whole work is at their lord's or lady's elbow and
# door. Then the chamber and hall staff, the porter (whose work IS the door),
# the butler and pantler, and the rest of the house's hands. A soul whose key
# is not here (a noble, a guard, a clerk) is not a servant for this purpose.
SERVICE_KEYS = ("page", "handmaid", "chambermaid", "hall_servant", "porter",
                "butler", "pantler", "laundress", "kitchen_boy",
                # A chambermaid turned nurse is a servant still; last, so no
                # older key's rank moves.
                "nursemaid")

ANSWERS = ("open", "through_door", "silent")


def _one(conn, q, params=None):
    try:
        res = conn.execute(q, params or {})
        return res.get_next() if res.has_next() else None
    except Exception:
        return None


def occupants(conn, player_id, room_id, locations, now_min):
    """Everyone who could answer a knock at `room_id`: the souls the live
    locations put there, less the player, any hidden sneaker (a hidden
    skulker answers no knock — even a stir would betray a presence they are
    at pains to conceal) and any babe in arms or small child
    (db.ages.is_small_child — a room holding only a child keeps its silence).
    Each: {cid, name, roles, role_key, is_placeholder, asleep, on_watch,
    owner, servant_rank}."""
    from db import sneak_state
    from db.ages import is_small_child
    from db.drama_engine import date_of_abs
    from db.memory_gen import _age_on
    try:
        members = sneak_state.roster_for_rooms(conn, locations or {},
                                               {room_id})
    except Exception as exc:
        print(f"[knock] occupants unread for {room_id}: {exc}")
        members = []
    owners = set()
    try:
        from db import door_locks
        row = door_locks._room_row(conn, room_id)
        owners = set(((row or {}).get("blob") or {}).get("owner_cids") or [])
    except Exception:
        owners = set()
    hour = (now_min % 1440) // 60
    today = date_of_abs(now_min)
    day_key = today.isoformat()
    out = []
    for m in members:
        cid = m["cid"]
        if cid == player_id:
            continue
        # A babe in arms or a small child does not go to the door.
        dob_row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob",
                       {"id": cid})
        if dob_row and is_small_child(_age_on(dob_row[0], today)):
            continue
        try:
            if player_id and sneak_state.hidden_from(conn, player_id, cid):
                continue
        except Exception:
            pass
        try:
            st = sneak_state._observer_state(m, hour, day_key) or {}
        except Exception:
            st = {}
        key = m.get("role_key")
        rank = SERVICE_KEYS.index(key) if key in SERVICE_KEYS else None
        # A servant of the KEEP on her half-day, standing in her kin's house (db/outings.py), is a
        # guest there, not a servant of the house: she must not jump the householder to the door.
        if rank is not None:
            try:
                from db import outings as _out_da
                if _out_da.away_now(conn, cid, today, now_min % 1440):
                    rank = None
            except Exception:
                pass
        out.append({**m,
                    "asleep": bool(st.get("asleep")),
                    "on_watch": bool(st.get("on_watch")),
                    "owner": cid in owners,
                    "servant_rank": rank})
    return out


def pick_answerer(occ):
    """The ONE soul who answers, or None. Awake before asleep; then a
    servant (in SERVICE_KEYS order), then an owner of the room, then anyone;
    the cid breaks ties so the pick is stable."""
    if not occ:
        return None

    def _key(o):
        if o["servant_rank"] is not None:
            tier, rank = 0, o["servant_rank"]
        elif o["owner"]:
            tier, rank = 1, 0
        else:
            tier, rank = 2, 0
        return (1 if o["asleep"] else 0, tier, rank, o["cid"])

    return sorted(occ, key=_key)[0]


def _who(conn, ans, now_min):
    """The answerer's own short description — name, calling, age — as the
    dialogue prompt names them (their station, never a container role)."""
    from db.masked_presence import station_role
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN c.name, c.roles, coalesce(c.is_noble, false), c.dob",
               {"id": ans["cid"]})
    name, roles, noble, dob = row if row else (ans.get("name"), ans.get("roles"),
                                                False, None)
    station = station_role(roles or [],
                           fallback=("a noble" if noble
                                     else "a servant of the house"),
                           conn=conn, cid=ans["cid"])
    age = None
    try:
        from db.drama_engine import date_of_abs
        today = date_of_abs(now_min)
        if dob:
            age = today.year - dob.year - ((today.month, today.day)
                                           < (dob.month, dob.day))
    except Exception:
        age = None
    who = f"{name or 'someone'}, {station}"
    if age is not None and age >= 0:
        who += f", {age} years old"
    return who


def _doing(conn, ans, room_id, now_min, locations):
    """What the answerer is about: the body block's own phrase (body_truth,
    the one resolver), else the schedule's activity words. None if unread."""
    act = None
    try:
        from db.drama_engine import date_of_abs
        from db.schedule_model import castle_activity, family_hour
        hour = (now_min % 1440) // 60
        day_key = date_of_abs(now_min).isoformat()
        if ans.get("role_key") is None:
            _r, act = family_hour(hour, day_key)
        else:
            _r, act = castle_activity(ans["role_key"], ans["cid"], day_key,
                                      hour)
            # on her half-day her kin's house is no kitchen (db/outings.py)
            try:
                from db import outings as _out_dd
                _lab = _out_dd.activity_now(conn, ans["cid"], date_of_abs(now_min),
                                            now_min % 1440)
                if _lab:
                    act = _lab
            except Exception:
                pass
    except Exception:
        act = None
    try:
        from db import body_truth
        truth = body_truth.body_truth(conn, ans["cid"], room_id=room_id,
                                      now_min=now_min, activity=act,
                                      locations=locations, is_player=False)
        phrase = ((truth or {}).get("state") or {}).get("phrase")
        if phrase:
            return phrase
    except Exception as exc:
        print(f"[knock] body phrase unread for {ans['cid']}: {exc}")
    if act:
        return act[0].lower() + act[1:]
    return None


def door_facts_for(conn, ans_cid, room_id, player_room, now_min, locations):
    """The door as the ANSWERER stands to it: barred on their side, whether
    its iron lock is turned, whether they hold its key, whether they can
    open it at all (a turned lock and no key: they cannot)."""
    from db import door_locks
    barred = barred_far = engaged = keyed = False
    if player_room:
        try:
            f = door_locks.door_facts(conn, room_id, player_room, now_min,
                                      locations, ans_cid, room_id)
            barred = (f["door"] == "barred" and f["bar_side"] == room_id)
            # barred from the KNOCKER's side (OPEN_ITEMS OI-455): she cannot lift a bar she
            # is on the wrong side of - it was read as no bar at all, so she could "open" it
            barred_far = (f["door"] == "barred" and bool(f["bar_side"])
                          and f["bar_side"] != room_id)
            if f["has_lock"]:
                engaged = door_locks.lock_engaged(conn, room_id, player_room)
                keyed = bool(f["holds_key"])
        except Exception as exc:
            print(f"[knock] door facts unread for {room_id}: {exc}")
    return {"barred": barred, "barred_far": barred_far, "engaged": engaged,
            "keyed": keyed, "can_open": ((not engaged) or keyed) and not barred_far}


def situation(conn, ans, room_id, player_room, now_min, locations):
    """Every fact the decision reads — and nothing about the knocker."""
    import scene_context
    row = _one(conn, "MATCH (r:LocationNode {id: $id}) RETURN r.name",
               {"id": room_id})
    room_name = (row[0] if row else None) or "the room"
    date = None
    try:
        from db.drama_engine import date_of_abs
        date = date_of_abs(now_min)
    except Exception:
        date = None
    hour_words = (f"{scene_context.clock_str(now_min % 1440)}, "
                  f"{scene_context.time_phase(now_min % 1440, date)}")
    woken = bool(ans.get("asleep"))
    facts = door_facts_for(conn, ans["cid"], room_id, player_room, now_min,
                           locations)
    return {"who": _who(conn, ans, now_min),
            "room_name": room_name,
            "hour_words": hour_words,
            "doing": None if woken else _doing(conn, ans, room_id, now_min,
                                               locations),
            "woken": woken,
            **facts}


_SCHEMA = {"type": "object",
           "properties": {"answer": {"type": "string", "enum": list(ANSWERS)}},
           "required": ["answer"], "additionalProperties": False}


def decide(client, sit):
    """ONE structured call as the answerer -> "open" | "through_door" |
    "silent", or None when the model could not be asked or answered nothing
    usable (the caller treats None as silent, and says so in the log)."""
    if client is None:
        print("[knock] no model to ask; the answerer keeps silent")
        return None
    user = door_words.knock_decision_user(
        who=sit["who"], room_name=sit["room_name"],
        hour_words=sit["hour_words"], doing=sit.get("doing"),
        woken=sit["woken"], barred=sit["barred"], can_open=sit["can_open"],
        barred_far=sit.get("barred_far", False))
    rf_schema = {"type": "json_schema",
                 "json_schema": {"name": "knock", "schema": _SCHEMA,
                                 "strict": True}}

    def _call(fmt):
        return client.chat.completions.create(
            model="default",
            messages=[{"role": "system",
                       "content": door_words.KNOCK_DECISION_SYSTEM},
                      {"role": "user", "content": user}],
            response_format=fmt, temperature=0.7, max_tokens=40,
            timeout=25.0, extra_body={"thinking_budget_tokens": 0})

    try:
        try:
            resp = _call(rf_schema)
        except Exception as exc:
            nm = type(exc).__name__
            # Only a 400 is a refused grammar. A refused key (401), no credit
            # (402), a rate limit (429) or a server fault (5xx) - the Claude
            # API edition's bridge answers these - must not be retried as one.
            _st = getattr(exc, "status_code", None)
            if "Timeout" in nm or "Connection" in nm or (_st is not None and _st != 400):
                raise
            print(f"[knock] grammar refused ({exc}); json_object instead")
            resp = _call({"type": "json_object"})
        msg = resp.choices[0].message
        raw = (getattr(msg, "content", None) or "").strip()
        if not raw:
            raw = (getattr(msg, "reasoning_content", None) or "").strip()
        from llm_util import extract_json_block
        data = json.loads(extract_json_block(raw or "{}"))
        ans = str((data or {}).get("answer") or "").strip().lower()
        if ans in ANSWERS:
            return ans
        print(f"[knock] unusable answer {raw[:80]!r}; silent")
        return None
    except Exception as exc:
        print(f"[knock] the decision failed ({exc}); silent")
        return None


def knock(conn, client, player_id, room_id, player_room, now_min, locations):
    """The whole question, asked once: who answers, and how.

    -> {"answer": "open"|"through_door"|"silent", "cid": answerer or None,
        "name": their TRUE name or None, "woken": bool, "situation": {...}}
    An empty room and a soul who keeps silent come back the same shape, so
    the caller can answer the player identically. `open` from a soul who
    cannot open the door (a turned lock, no key) is `through_door`."""
    occ = occupants(conn, player_id, room_id, locations, now_min)
    ans = pick_answerer(occ)
    if ans is None:
        _rn = _one(conn, "MATCH (r:LocationNode {id: $id}) RETURN r.name",
                   {"id": room_id})
        print(f"[knock] {(_rn[0] if _rn else None) or room_id} answerer=none "
              "woken=False answer=silent")
        return {"answer": "silent", "cid": None, "name": None,
                "woken": False, "situation": None}
    sit = situation(conn, ans, room_id, player_room, now_min, locations)
    answer = decide(client, sit) or "silent"
    if answer == "open" and not sit["can_open"]:
        answer = "through_door"
    print(f"[knock] {sit['room_name']} answerer={ans.get('name')} "
          f"woken={sit['woken']} answer={answer}")
    return {"answer": answer, "cid": ans["cid"], "name": ans.get("name"),
            "woken": sit["woken"], "situation": sit,
            "is_placeholder": bool(ans.get("is_placeholder"))}
