"""
The fight, body, physician and bed-rest router (Fight & Health Overhaul, B6-api).

Routes:
  GET  /api/fight/state          — public part of fight.current(conn), or null
  POST /api/fight/start          — {target_cid, mode: "fists"|"steel"}
  POST /api/fight/move           — {move}
  POST /api/fight/challenge      — {target_cid, terms}
  POST /api/fight/trial          — {case_id}
  POST /api/fight/seize          — {target_cid}
  POST /api/fight/arm_wrestle    — {target_cid, wager}
  GET  /api/body/{cid}/loot      — arms.loot_list
  POST /api/body/{cid}/take      — {item_ids} -> arms.loot_take
  POST /api/body/{cid}/carry     — immediate carry for that body
  POST /api/physician/tend       — {patient_cid}
  POST /api/physician/summon     — {patient_cid}
  POST /api/rest/keep_bed        — {hours}
"""
from __future__ import annotations

import datetime
import sys
from fastapi import APIRouter
from pydantic import BaseModel

from db import arms
from db import conditions
from db import fight
from db import fight_law
from db import order_engine
from db import physician_engine
from db import purse

router = APIRouter()

_conn = None

# The talk after a fight (B8). Process-local: {player_id: record}, written when
# the player's fight ends, dropped when any fight starts / is abandoned / is
# seized, and on configure (a save load or a world switch). fight.py never
# imports this module: it calls the hook registered below.
_LAST_FIGHT: dict[str, dict] = {}
AFTER_TALK_WINDOW_MIN = 30


def clear_last_fight(why: str = "") -> None:
    _LAST_FIGHT.clear()


fight.add_reset_hook(clear_last_fight)



def configure(conn) -> None:
    global _conn
    _conn = conn
    clear_last_fight("configure")
    if conn is None:
        return
    try:
        fight.configure(conn)
    except Exception as exc:
        print(f"[fight] configure skipped: {exc}")
    try:
        # A gate fight resumed after a restart must have its end hook armed
        # (the fight module forgets hooks across a restart), or yielding
        # never begins captivity.
        from db import war_leaguer
        war_leaguer._ensure_gate_hook()
    except Exception as exc:
        print(f"[fight] gate hook skipped: {exc}")
    try:
        conditions.configure(conn)
    except Exception as exc:
        print(f"[cond] configure skipped: {exc}")
    try:
        from db import bodies
        bodies.configure(conn)
    except Exception as exc:
        print(f"[body] configure skipped: {exc}")


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------

class FightStartRequest(BaseModel):
    target_cid: str
    mode: str = "fists"


class FightMoveRequest(BaseModel):
    move: str
    target: str = ""  # the foe his Strike / Restrain / Feed is aimed at (optional)
    feed_kind: str = ""  # optional: "drain" | "kill" for move="feed"


class FightChallengeRequest(BaseModel):
    target_cid: str
    terms: str = "yield"


class FightTrialRequest(BaseModel):
    case_id: str


class FightSeizeRequest(BaseModel):
    target_cid: str


class ArmWrestleRequest(BaseModel):
    target_cid: str
    wager: int = 0


class BodyTakeRequest(BaseModel):
    item_ids: list[str] | str = []


class PhysicianRequest(BaseModel):
    patient_cid: str = ""
    # WP-S2: WHICH healer the lord clicked. Empty = the lord's own household healer (free) first,
    # then a town healer (paid). When given it must be a healer standing in the patient's room.
    physician_cid: str = ""


class KeepBedRequest(BaseModel):
    hours: int = 1


def _field(req, name: str, default=None):
    if isinstance(req, dict):
        return req.get(name, default)
    return getattr(req, name, default)


# ---------------------------------------------------------------------------
# Helpers: player id, live locations, room lookup, clock, talk close
# ---------------------------------------------------------------------------

def _player_id() -> str | None:
    if _conn is None:
        return None
    res = _conn.execute(
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id ORDER BY c.id LIMIT 1"
    )
    return res.get_next()[0] if res.has_next() else None


def _live_locations() -> dict | None:
    try:
        m = sys.modules.get("main")
        if m is not None:
            locs = getattr(m, "character_locations", None)
            if isinstance(locs, dict):
                return locs
    except Exception:
        pass
    return None


def _char_room_db(cid: str | None) -> str | None:
    if not cid or _conn is None:
        return None
    # Standing nodes only (Room or outdoor ground) — never a Structure, which
    # parked castle/town NPCs point LOCATED_IN at while their live room lives
    # in character_locations (fight_api_probe).
    res = _conn.execute(
        "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE coalesce(l.type, '') <> 'Structure' "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"cid": str(cid)},
    )
    return res.get_next()[0] if res.has_next() else None


def _char_room(cid: str | None) -> str | None:
    if not cid or _conn is None:
        return None
    locs = _live_locations()
    if isinstance(locs, dict) and locs.get(cid):
        return str(locs[cid])
    db_room = _char_room_db(cid)
    if db_room:
        return db_room
    return None


def _in_room(cid: str | None, room_id: str | None) -> bool:
    if not cid or not room_id or _conn is None:
        return False
    from db import earshot
    locs = _live_locations()
    if not isinstance(locs, dict) or not locs.get(cid):
        db_room = _char_room_db(cid)
        if db_room:
            locs = {**(locs or {}), cid: db_room}
    return earshot.at_hand(room_id, cid, locs or {})


def _synced_locations(room_id: str | None, *cids: str) -> dict | None:
    """Return a locations mapping suitable for `fight` / `fight_law`.

    When `main.character_locations` is populated, only fill a missing `cid`
    (never overwrite an entry already in the live map).
    """
    locs = _live_locations()
    if not isinstance(locs, dict):
        return None
    merged = dict(locs)
    for cid in cids:
        if not cid or merged.get(cid):
            continue
        db_r = _char_room_db(cid)
        if db_r:
            merged[cid] = db_r
        elif room_id:
            merged[cid] = room_id
    return merged


def _now_min() -> int:
    if _conn is None:
        return 0
    from db import drama_engine
    return int(drama_engine.now_abs(_conn))


def _end_open_talk(pid: str | None) -> bool:
    """If a talk (parley) is open, close it through main.post_parley_leave."""
    if _conn is None:
        return False
    talk_open = False
    try:
        r = _conn.execute("MATCH (g:GameState) RETURN coalesce(g.current_mode, 'solo')")
        if r.has_next() and r.get_next()[0] == "parley":
            talk_open = True
    except Exception:
        pass
    try:
        m = sys.modules.get("main")
        if m is not None:
            members = getattr(m, "active_parley_members", None)
            if members and (set(members) - ({pid} if pid else set())):
                talk_open = True
            if talk_open and hasattr(m, "post_parley_leave"):
                m.post_parley_leave()
                return True
    except Exception as exc:
        print(f"[fight] talk close via main skipped: {exc}")
    if talk_open:
        try:
            _conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
            return True
        except Exception:
            pass
    return False


def _settle_trial_if_needed(pre_fight: dict | None, outcome: dict | None, now_min: int) -> dict | None:
    """When an interactive `kind == 'trial'` fight carrying `case_id` ends,
    settle the case with the same verdict code `fight_law.trial_by_combat` uses."""
    if _conn is None or not isinstance(pre_fight, dict) or not isinstance(outcome, dict):
        return None
    if (pre_fight.get("kind") or outcome.get("kind")) != "trial":
        return None
    case_id = str(pre_fight.get("case_id") or outcome.get("case_id") or "").strip()
    if not case_id:
        return None
    outcome["case_id"] = case_id
    try:
        # ONE settling path (fight_law.record already ran it when the fight
        # ended; this returns its result, and settles only if it somehow did not).
        return fight_law._settle_trial_case(_conn, case_id, outcome, int(now_min or 0))
    except Exception as exc:
        print(f"[law] trial settlement failed on {case_id}: {exc}")
        return None


# ---------------------------------------------------------------------------
# Fight routes
# ---------------------------------------------------------------------------

@router.get("/api/fight/state")
def get_fight_state():
    """Return the public part of `fight.current(conn)` (or null)."""
    if _conn is None:
        return None
    cur = fight.current(_conn)
    if not cur:
        return None
    pub = fight._public_state(cur, conn=_conn)
    if cur.get("case_id"):
        pub["case_id"] = cur["case_id"]
    return pub


def start_ambush_fight(
    conn, attacker_cid: str, target_cid: str, room_id: str, now_min: int, *,
    crime_kind: str = "bite", stake: str = "drain", locations=None,
    masked: bool = False, events_out: list | None = None,
) -> dict:
    """Start an interactive fight (or quick NPC fight) escalating a failed ambush,
    symmetrically whether the player is attacker or victim."""
    if conn is None or not attacker_cid or not target_cid or attacker_cid == target_cid:
        return {"ok": False, "reason": "invalid fighters"}
    ck, st = str(crime_kind or "bite").strip().lower(), str(stake or "drain").strip().lower()
    raw_a, raw_t = arms.weapon_of(conn, attacker_cid) or "fists", arms.weapon_of(conn, target_cid) or "fists"
    try:
        from db import vampire as _vamp
        is_vamp = bool(_vamp.is_vampire_cid(conn, attacker_cid))
    except Exception:
        is_vamp = False
    if ck == "bite":
        a_wep, t_wep = ("bite" if is_vamp else raw_a), raw_t
        kind = "steel" if fight._is_steel(t_wep) else "brawl"
    else:
        a_wep, t_wep = raw_a, raw_t
        kind = "steel" if (ck == "murder" or fight._is_steel(a_wep) or fight._is_steel(t_wep)) else "brawl"
    locs = dict(locations) if isinstance(locations, dict) else dict(_live_locations() or {})
    if room_id:
        locs.setdefault(attacker_cid, room_id)
        locs.setdefault(target_cid, room_id)
    meta = {"ambush_escalation": True, "crime_kind": ck, "bite_escalation": ck == "bite",
            "stake": st, "masked": bool(masked)}
    return fight.start(
        conn, [attacker_cid], [target_cid], kind=kind, room_id=room_id or "",
        now_min=int(now_min or 0),
        aims={attacker_cid: "kill" if (st == "kill" or ck == "murder") else "hurt", target_cid: "defend"},
        weapons={attacker_cid: a_wep, target_cid: t_wep},
        locations=locs or None, events_out=events_out if isinstance(events_out, list) else [], meta=meta)


@router.post("/api/fight/start")
def post_fight_start(req: FightStartRequest):
    """Start a player fight against `target_cid` in his room (`fists` or `steel`)."""
    if _conn is None:
        return {"ok": False, "reason": "database not connected"}
    target_cid = str(_field(req, "target_cid", "") or "").strip()
    mode = str(_field(req, "mode", "fists") or "fists").strip().lower()
    if mode not in ("fists", "steel"):
        return {"ok": False, "reason": f"unknown mode {mode!r}"}

    from db import earshot
    with earshot.lord_scope():
        pid = _player_id()
        if not pid:
            return {"ok": False, "reason": "no player found"}
        if not target_cid or target_cid == pid:
            return {"ok": False, "reason": "invalid target"}

        room_id = _char_room(pid)
        if not room_id or not _in_room(target_cid, room_id):
            return {"ok": False, "reason": "target is not in this room"}

        if mode == "steel":
            p_weapon = arms.weapon_of(_conn, pid)
            if not p_weapon or p_weapon == "fists":
                print(f"[fight] steel start refused: {pid} carries no weapon")
                return {"ok": False, "reason": "you carry no weapon"}
            t_weapon = arms.weapon_of(_conn, target_cid)
            kind = "steel"
            weapons = {pid: p_weapon, target_cid: t_weapon}
        else:
            kind = "brawl"
            weapons = {pid: "fists", target_cid: "fists"}

        # Refuse during a pending succession before closing any open talk.
        g_row = _conn.execute(
            "MATCH (g:GameState) RETURN coalesce(g.fight_state, ''), coalesce(g.succession, '')"
        )
        if g_row.has_next():
            cur_fs, cur_succ = g_row.get_next()
            if str(cur_succ or "").strip():
                return {"ok": False, "reason": "succession is pending"}
            if str(cur_fs or "").strip():
                return {"ok": False, "reason": "already in a fight"}

        _end_open_talk(pid)

        now_min = _now_min()
        events: list = []
        locs = _synced_locations(room_id, pid, target_cid)
        res = fight.start(
            _conn,
            [pid],
            [target_cid],
            kind=kind,
            room_id=room_id,
            now_min=now_min,
            aims={pid: "hurt", target_cid: "defend"},
            weapons=weapons,
            locations=locs,
            events_out=events,
        )
        return res


@router.post("/api/fight/move")
def post_fight_move(req: FightMoveRequest):
    """Advance one exchange of the active fight; passes `player_died` through."""
    if _conn is None:
        return {"ok": False, "reason": "database not connected", "player_died": False}
    move = str(_field(req, "move", "") or "").strip().lower()
    from db import earshot
    with earshot.lord_scope():
        pre = fight.current(_conn)
        now_min = _now_min()
        events: list = []
        room_id = (pre or {}).get("room_id") or _char_room(_player_id())
        fighter_cids = list(((pre or {}).get("fighters") or {}).keys())
        locs = _synced_locations(room_id, *fighter_cids)

        res = fight.exchange(
            _conn,
            move,
            now_min,
            events_out=events,
            locations=locs,
            target=str(_field(req, "target", "") or "") or None,
            feed_kind=str(_field(req, "feed_kind", "") or "") or None,
        )
        if res.get("ok") and move == "taunt":
            try:
                _voice_taunt(res)
            except Exception as exc:
                print(f"[fight] taunt reply skipped: {exc}")
        if res.get("ended") and res.get("outcome"):
            trial_res = _settle_trial_if_needed(pre, res["outcome"], now_min)
            if trial_res is not None:
                res["trial"] = trial_res
            if not res.get("player_died"):
                try:
                    _record_last_fight(res, now_min)
                except Exception as exc:
                    print(f"[fight] last-fight record skipped: {exc}")
        res["player_died"] = bool(res.get("player_died", False))
        return res


# ---------------------------------------------------------------------------
# The Taunt's spoken reply (B8 1b)
# ---------------------------------------------------------------------------

def _taunt_client():
    """The model client for a one-line reply: the game's own, with no retries
    (a retry stacks seconds onto a fight the lord is waiting on)."""
    import mainref
    m = mainref.live_main()
    client = getattr(m, "ai_client", None) if m is not None else None
    if client is None:
        return None
    return client.with_options(max_retries=0)


def _hear_in_room(m, room_id: str, pid: str, foe_cid: str, shown: str, text: str) -> None:
    """Put the foe's shouted line into the room's talk record, under the name
    the lord may use, the way the knock files a line: the room's transcript and
    every soul in the room's own witnessed history."""
    line = f"\"{text}\""
    try:
        # Stamped with WHO said it (as parley_turn stamps a turn), so the
        # foe's prompt knows the shout was his own even under a masked name.
        from db import when as _when
        line = _when.said(line, _when.current_abs(), speaker_id=foe_cid)
    except Exception:
        pass
    m.session_history.append((shown, line))
    locs = getattr(m, "character_locations", None) or {}
    heard = {foe_cid}
    from db import earshot as _ear_hr
    if room_id and _ear_hr.street_of(room_id) is not None and _conn is not None:
        heard |= _ear_hr.heard_now(_conn, pid or _player_id(), locs)
    else:
        for cid, r in list(locs.items()):
            if room_id and r == room_id and cid != pid:
                heard.add(cid)
    heard.discard(pid)
    for cid in heard:
        m.witnessed_history.setdefault(cid, []).append((shown, line))


def _voice_taunt(res: dict) -> None:
    """After the exchange: when the player's taunt has a line and its foe is
    neither dead nor out, ask the model for the foe's reply and hang it on the
    taunt line as `say`. NO fallback line: with the model off or failing the
    line simply has no `say`."""
    state = res.get("state") or {}
    pid = _player_id()
    tline = None
    for ln in reversed(res.get("lines") or []):
        if ln.get("move") == "taunt" and ln.get("actor") == pid:
            tline = ln
            break
    if not tline:
        return
    foe_cid = str(tline.get("target") or "")
    foe_f = (state.get("fighters") or {}).get(foe_cid) or {}
    if (not foe_f or foe_f.get("dead") or foe_f.get("out")
            or foe_f.get("yielded") or foe_f.get("fled")):
        return
    goaded = tline.get("band") == "win"

    from db import fight_voice
    import parley_session
    with parley_session.player_lane():
        reply = fight_voice.taunt_reply(_taunt_client(), _conn, state, foe_cid, pid, goaded)
    if not reply:
        return
    tline["say"] = reply

    # Persist on the fight's own log only while the fight is still live; never
    # write a _public_state copy back.
    if not res.get("ended"):
        cur = fight.current(_conn)
        if cur and cur.get("fight_id") == state.get("fight_id") and not cur.get("ended"):
            for ent in reversed(cur.get("log") or []):
                if (ent.get("move") == "taunt" and ent.get("n") == tline.get("n")
                        and ent.get("target") == foe_cid and ent.get("actor") == pid):
                    ent["say"] = reply
                    fight._save_fight_state(_conn, cur)
                    break

    # What he shouted is in the room's record, so the talk afterwards knows it.
    import mainref
    m = mainref.live_main()
    if m is None or not hasattr(m, "session_history"):
        return
    row = _conn.execute(
        "MATCH (c:Character {id: $id}) RETURN c.name, c.roles", {"id": foe_cid})
    if row.has_next():
        true_name, roles = row.get_next()
    else:
        true_name, roles = foe_f.get("name") or "someone", []
    try:
        shown = m.masked_turn_name(pid, foe_cid, true_name, roles)
    except Exception:
        shown = true_name
    # The model took seconds: file the shout only if the lord is still in the
    # room it was shouted in (a walk out mid-call must not carry it along).
    room_id = str(state.get("room_id") or "")
    if room_id and _char_room(pid) != room_id:
        return
    _hear_in_room(m, room_id, pid, foe_cid, shown, reply)


# ---------------------------------------------------------------------------
# The record of the last fight, and the talk after it (B8 1c)
# ---------------------------------------------------------------------------

def _record_last_fight(res: dict, now_min: int) -> None:
    """Write the last-fight record from a finished exchange result (the public
    state carries every fighter's flags, the log and the outcome)."""
    state = res.get("state") or {}
    fighters = state.get("fighters") or {}
    pf = next((f for f in fighters.values() if f.get("is_player")), None)
    if not pf:
        return
    pid = pf["cid"]
    others = [f for f in fighters.values() if f.get("side") != pf.get("side")]
    if not others:
        return
    log = list(state.get("log") or [])

    def _is_guard(f):
        return bool(f.get("guard"))

    def _gone(f):
        return bool(f.get("dead") or f.get("fled") or f.get("out"))

    # PRIMARY FOE: the one the player struck / targeted most; a tie goes to
    # the one who drew first, else to the one who began it (side order); a
    # guard who joined mid-fight is never preferred over a foe of the fight.
    pool = [f for f in others if not _is_guard(f)] or others
    hits = {f["cid"]: 0 for f in pool}
    for ln in log:
        if (ln.get("actor") == pid and ln.get("target") in hits
                and ln.get("move") in ("strike", "finish", "restrain", "taunt")):
            hits[ln["target"]] += 1
    drew = str(state.get("drew_first") or "")
    order = list(state.get("a") or []) + list(state.get("b") or [])
    # One ranking: most struck at, then who drew first, then side order. The
    # top one is the foe; if he is gone, the best-ranked one still standing.
    ranked = sorted(pool, key=lambda f: (-hits[f["cid"]],
                                         0 if f["cid"] == drew else 1,
                                         order.index(f["cid"]) if f["cid"] in order else 99))
    foe = ranked[0]
    if _gone(foe):
        alt = [f for f in ranked if not _gone(f) and not _is_guard(f)]
        if alt:
            foe = alt[0]
    foe_cid = foe["cid"]

    try:
        from db import fight as _fight
        steel = any(_fight._is_steel(f.get("weapon", "fists")) for f in (pf, foe))
    except Exception:
        steel = False
    ws = str(state.get("winner_side") or "")
    if ws and ws == pf.get("side"):
        winner = "player"
    elif ws:
        winner = "foe"
    else:
        winner = "none"
    held_by = str(foe.get("held_by") or "")
    _LAST_FIGHT[pid] = {
        "fight_id": str(state.get("fight_id") or ""),
        "foe": foe_cid,
        "room": str(state.get("room_id") or ""),
        "at": int(now_min),
        "kind": str(state.get("kind") or "brawl"),
        "mode": "steel" if steel else "fists",
        "began": "player" if pid in (state.get("a") or []) else "foe",
        "winner": winner,
        "foe_yielded": bool(foe.get("yielded")),
        "foe_spared": bool(foe.get("spared")),
        "player_yielded": bool(pf.get("yielded")),
        "player_spared": bool(pf.get("spared")),
        "foe_out": bool(foe.get("out") or foe.get("dead")),
        "foe_fled": bool(foe.get("fled")),
        "player_out": bool(pf.get("out") or pf.get("dead")),
        "player_fled": bool(pf.get("fled")),
        "foe_held_by_guard": bool((held_by and held_by != pid)
                                  or state.get("ended_by") == "parted"),
        "goaded": any(ln.get("move") == "taunt" and ln.get("actor") == pid
                      and ln.get("target") == foe_cid and ln.get("band") == "win"
                      for ln in log),
        "says": [str(ln["say"]) for ln in log
                 if ln.get("move") == "taunt" and ln.get("say")],
        "talk_opened": False,
        "talk_closed": False,
    }


def mark_talk_closed() -> None:
    """The talk the fight opened has closed (main._clear_parley_state)."""
    for rec in _LAST_FIGHT.values():
        if rec.get("talk_opened"):
            rec["talk_closed"] = True


def talk_after_fight_record(npc_cid: str, now_min: int) -> dict | None:
    """The record, when `npc_cid` is the foe of a fight whose after-talk is
    open and still within the half hour; else None (main's prompt block)."""
    for rec in _LAST_FIGHT.values():
        if (rec.get("foe") == npc_cid and rec.get("talk_opened")
                and not rec.get("talk_closed")
                and int(now_min) - int(rec.get("at", 0)) <= AFTER_TALK_WINDOW_MIN):
            return rec
    return None


@router.post("/api/fight/after_talk")
def post_fight_after_talk():
    """Open the talk that follows the player's last fight: only while both
    stand conscious in the same room within half an hour, and never after a
    trial, an abandoned fight, a flight, or a foe held or gaoled."""
    if _conn is None:
        return {"ok": False, "reason": "database not connected"}
    pid = _player_id()
    if not pid:
        return {"ok": False, "reason": "no player found"}
    rec = _LAST_FIGHT.get(pid)
    if not rec:
        return {"ok": False, "reason": "no recent fight"}
    if rec.get("talk_opened"):
        return {"ok": False, "reason": "already talked"}
    now_min = _now_min()
    if now_min - int(rec.get("at", 0)) > AFTER_TALK_WINDOW_MIN:
        return {"ok": False, "reason": "too long ago"}
    if rec.get("kind") == "trial":
        return {"ok": False, "reason": "a trial"}
    if rec.get("player_out") or rec.get("player_fled"):
        return {"ok": False, "reason": "you are not in a state to talk"}
    if rec.get("foe_out") or rec.get("foe_fled") or rec.get("foe_held_by_guard"):
        return {"ok": False, "reason": "the foe cannot talk"}
    foe_cid = str(rec.get("foe") or "")
    room_id = str(rec.get("room") or "")
    if not foe_cid or not room_id:
        return {"ok": False, "reason": "no foe"}

    d_row = _conn.execute(
        "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)", {"id": pid})
    if not d_row.has_next() or d_row.get_next()[0]:
        return {"ok": False, "reason": "you are dead"}
    f_row = _conn.execute(
        "MATCH (c:Character {id: $id}) "
        "RETURN coalesce(c.is_dead, false), coalesce(c.gaoled_until_day, 0)",
        {"id": foe_cid})
    if not f_row.has_next():
        return {"ok": False, "reason": "no foe"}
    f_dead, f_gaol = f_row.get_next()
    if f_dead:
        return {"ok": False, "reason": "the foe is dead"}
    if int(f_gaol or 0) > max(1, int(now_min) // 1440):
        return {"ok": False, "reason": "the foe is gaoled"}

    from db import earshot
    with earshot.lord_scope(extra=(foe_cid,)):
        if not _in_room(pid, room_id) or not _in_room(foe_cid, room_id):
            return {"ok": False, "reason": "not in the same room"}
        if fight.current(_conn):
            return {"ok": False, "reason": "a fight is live"}
        m_row = _conn.execute("MATCH (g:GameState) RETURN coalesce(g.current_mode, 'solo')")
        if m_row.has_next() and m_row.get_next()[0] == "parley":
            return {"ok": False, "reason": "a talk is open"}
        try:
            import mainref
            m = mainref.live_main()
            members = getattr(m, "active_parley_members", None) if m is not None else None
            if members and (set(members) - {pid}):
                return {"ok": False, "reason": "a talk is open"}
            opener = getattr(m, "_open_parley_after_fight", None) if m is not None else None
        except Exception:
            opener = None
        if opener is None:
            return {"ok": False, "reason": "the game is not running"}

        res = opener(_conn, pid, foe_cid, "you had just come to blows with them")
        if not res.get("ok"):
            return {"ok": False, "reason": res.get("reason") or "could not open a talk"}
        rec["talk_opened"] = True
        return {"ok": True, "npc": {"id": res["id"], "name": res["name"]}}


_TERMS_TO_KIND = {
    "first_blood": "duel_first_blood",
    "duel_first_blood": "duel_first_blood",
    "yield": "duel_yield",
    "duel_yield": "duel_yield",
    "death": "duel_death",
    "duel_death": "duel_death",
}


@router.post("/api/fight/challenge")
def post_fight_challenge(req: FightChallengeRequest):
    """Issue a formal duel challenge via `fight_law.challenge`; if accepted, start the duel."""
    if _conn is None:
        return {"ok": False, "accepted": False, "reason": "database not connected"}
    target_cid = str(_field(req, "target_cid", "") or "").strip()
    raw_terms = str(_field(req, "terms", "yield") or "yield").strip().lower()
    kind = _TERMS_TO_KIND.get(raw_terms)
    if not kind:
        return {"ok": False, "accepted": False, "reason": f"unknown duel terms {raw_terms!r}"}

    from db import earshot
    with earshot.lord_scope():
        pid = _player_id()
        if not pid or not target_cid or target_cid == pid:
            return {"ok": False, "accepted": False, "reason": "invalid target"}

        room_id = _char_room(pid)
        if not room_id or not _in_room(target_cid, room_id):
            return {"ok": False, "accepted": False, "reason": "target is not in this room"}

        now_min = _now_min()
        ch = fight_law.challenge(_conn, pid, target_cid, kind, now_min)
        if not ch.get("accepted"):
            return {
                "ok": True,
                "accepted": False,
                "reason": ch.get("reason", "refused"),
                "deed_id": ch.get("deed_id"),
            }

        _end_open_talk(pid)
        aim = "kill" if kind == "duel_death" else "sport"
        p_w = arms.weapon_of(_conn, pid)
        t_w = arms.weapon_of(_conn, target_cid)
        weapons = {
            pid: "sword" if p_w == "fists" else p_w,
            target_cid: "sword" if t_w == "fists" else t_w,
        }
        events: list = []
        locs = _synced_locations(room_id, pid, target_cid)
        started = fight.start(
            _conn,
            [pid],
            [target_cid],
            kind=kind,
            room_id=room_id,
            now_min=now_min,
            aims={pid: aim, target_cid: aim},
            weapons=weapons,
            locations=locs,
            events_out=events,
        )
        return {
            "ok": bool(started.get("ok")),
            "accepted": True,
            "reason": ch.get("reason", ""),
            **started,
        }


@router.post("/api/fight/trial")
def post_fight_trial(req: FightTrialRequest):
    """Start the player's interactive trial-by-combat (`kind == 'trial'`) carrying `case_id`."""
    if _conn is None:
        return {"ok": False, "reason": "database not connected"}
    case_id = str(_field(req, "case_id", "") or "").strip()
    if not case_id:
        return {"ok": False, "reason": "missing case_id"}

    from db import justice_engine as je
    case = je.case_of(_conn, case_id)
    if not isinstance(case, dict):
        return {"ok": False, "reason": "no such matter"}
    if not fight_law.can_trial_by_combat(_conn, case):
        return {"ok": False, "reason": "trial by combat is not open on this matter"}

    pid = _player_id()
    accused = case.get("accused_id") or ""
    accuser = case.get("accuser_id") or case.get("victim_id") or ""
    if pid not in (accused, accuser):
        return {"ok": False, "reason": "you are not a party to this trial"}

    room_id = _char_room(pid) or _char_room(accused) or _char_room(accuser) or ""
    other_cid = accuser if pid == accused else accused
    if room_id and not _in_room(other_cid, room_id):
        # Ensure both combatant rooms are aligned when court is in session.
        other_room = _char_room(other_cid)
        if other_room:
            room_id = other_room

    _end_open_talk(pid)
    fight_law.demand_trial_by_combat(case["id"], False)

    now_min = _now_min()
    # The accuser's side: himself, or (an NPC accuser) his household's champion.
    if accuser != pid:
        accuser = fight_law._trial_champion(
            _conn, accuser, case.get("fort_id") or "", exclude_cid=accused) or accuser
    w_acc = arms.weapon_of(_conn, accused)
    w_usr = arms.weapon_of(_conn, accuser)
    weapons = {
        accused: "sword" if w_acc == "fists" else w_acc,
        accuser: "sword" if w_usr == "fists" else w_usr,
    }
    events: list = []
    locs = _synced_locations(room_id, accused, accuser)
    return fight.start(
        _conn,
        [accused],
        [accuser],
        kind="trial",
        room_id=room_id,
        now_min=now_min,
        aims={accused: "sport", accuser: "sport"},
        weapons=weapons,
        locations=locs,
        events_out=events,
        case_id=case["id"],
    )


def _is_fort_ruler_at_own_seat(pid: str, room_id: str) -> tuple[bool, str]:
    """Return `(is_ruler_here, fort_id)` for `pid` standing in `room_id`."""
    if not pid or not room_id or _conn is None:
        return False, ""
    fort_id = fight_law._fort_of_room(_conn, room_id)
    if not fort_id:
        return False, ""
    try:
        from db import justice_engine as je
        soke_lord, _t, _p = je._soke_lord(_conn, fort_id)
        if soke_lord == pid:
            return True, fort_id
        county = je.county_of(_conn, fort_id)
        if county:
            c_lord, _ct, _cp, _cl = je._county_lord(_conn, county)
            if c_lord == pid:
                return True, fort_id
    except Exception:
        pass
    row = _conn.execute(
        "MATCH (c:Character {id: $pid})-[:HOLDS_TITLE]->(:TitleNode)-[:GOVERNS]->(l:LocationNode {id: $fid}) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"pid": pid, "fid": fort_id},
    )
    if row.has_next():
        return True, fort_id
    return False, fort_id


@router.post("/api/fight/seize")
def post_fight_seize(req: FightSeizeRequest):
    """Ruler at his own seat orders his guards in the room to subdue and seize `target_cid`."""
    if _conn is None:
        return {"ok": False, "reason": "database not connected"}
    target_cid = str(_field(req, "target_cid", "") or "").strip()
    from db import earshot
    with earshot.lord_scope():
        pid = _player_id()
        if not pid or not target_cid or target_cid == pid:
            return {"ok": False, "reason": "invalid target"}

        room_id = _char_room(pid)
        if not room_id or not _in_room(target_cid, room_id):
            return {"ok": False, "reason": "target is not in this room"}

        is_ruler_here, fort_id = _is_fort_ruler_at_own_seat(pid, room_id)
        if not is_ruler_here:
            return {"ok": False, "reason": "only the ruler at his own seat may order a seizure"}

        now_min = _now_min()
        locs = _synced_locations(room_id, pid, target_cid)
        onl = fight_law.onlookers(
            _conn,
            room_id,
            exclude={pid, target_cid},
            locations=locs,
            now_min=now_min,
        )
        guards = list(onl.get("guards") or [])
        if not guards:
            return {"ok": False, "reason": "no guards in the room"}

        _end_open_talk(pid)
        clear_last_fight("seize")

        aims = {g: "subdue" for g in guards}
        aims[target_cid] = "defend"
        events: list = []
        q_res = fight.quick(
            _conn,
            guards,
            [target_cid],
            kind="brawl",
            room_id=room_id,
            now_min=now_min,
            aims=aims,
            locations=locs,
            events_out=events,
        )
        if not q_res.get("ok"):
            return q_res

        outcome = q_res.get("outcome") or q_res
        t_state = (outcome.get("fighters") or {}).get(target_cid) or {}
        guards_won = (
            outcome.get("winner_side") == "a"
            or bool(t_state.get("restrained"))
            or bool(t_state.get("yielded"))
            or outcome.get("ended_by") in ("restrained", "out", "yield")
        ) and not t_state.get("dead") and not t_state.get("fled")

        seized = False
        case_id = None
        if guards_won:
            # Run fight_law.record's seize path with the target marked as the restrained offender.
            seize_outcome = dict(outcome)
            seize_outcome["drew_first"] = target_cid
            seize_outcome["ended_by"] = "restrained"
            seize_fighters = {
                k: dict(v) for k, v in (outcome.get("fighters") or {}).items() if isinstance(v, dict)
            }
            if target_cid in seize_fighters:
                seize_fighters[target_cid]["restrained"] = True
            seize_outcome["fighters"] = seize_fighters
            deed_ids = fight_law.record(
                _conn,
                seize_outcome,
                now_min,
                events_out=events,
                locations=locs,
            )
            for did in reversed(deed_ids or []):
                c_row = _conn.execute(
                    "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                    "RETURN k.id ORDER BY k.id LIMIT 1",
                    {"d": did},
                )
                if c_row.has_next():
                    case_id = c_row.get_next()[0]
                    break

            d_ord = max(1, int(now_min) // 1440)
            g_chk = _conn.execute(
                "MATCH (c:Character {id: $id}) RETURN coalesce(c.gaoled_until_day, 0)",
                {"id": target_cid},
            )
            seized = bool(g_chk.has_next() and int(g_chk.get_next()[0] or 0) > d_ord)
            if not seized or not case_id:
                try:
                    did = deed_ids[-1] if deed_ids else None
                    if not did:
                        from db import deeds
                        did = deeds.record(
                            _conn,
                            "assault",
                            target_cid,
                            victim_id=pid,
                            place_id=room_id,
                            minute=int(now_min),
                            crime_key="assault",
                            witnesses=guards,
                        )
                    pressed_case = fight_law._press_and_maybe_seize(
                        _conn,
                        guards[0],
                        target_cid,
                        did,
                        room_id,
                        int(now_min),
                        events,
                        do_seize=not seized,
                        locations=locs,
                    )
                    if pressed_case and not case_id:
                        case_id = pressed_case
                    g_chk2 = _conn.execute(
                        "MATCH (c:Character {id: $id}) RETURN coalesce(c.gaoled_until_day, 0)",
                        {"id": target_cid},
                    )
                    seized = bool(
                        (g_chk2.has_next() and int(g_chk2.get_next()[0] or 0) > d_ord)
                        or case_id
                    )
                except Exception as exc:
                    print(f"[law] ruler seize fallback failed on {target_cid}: {exc}")

        return {
            "ok": True,
            "seized": seized,
            "case_id": case_id,
            "guards": guards,
            "outcome": outcome,
            "events": events,
        }


@router.post("/api/fight/arm_wrestle")
def post_fight_arm_wrestle(req: ArmWrestleRequest):
    """Run a friendly arm-wrestle with optional coin wager via `fight_law.arm_wrestle`."""
    if _conn is None:
        return {"ok": False, "reason": "database not connected"}
    target_cid = str(_field(req, "target_cid", "") or "").strip()
    wager = int(_field(req, "wager", 0) or 0)
    from db import earshot
    with earshot.lord_scope():
        pid = _player_id()
        if not pid or not target_cid or target_cid == pid:
            return {"ok": False, "reason": "invalid target"}

        room_id = _char_room(pid)
        if not room_id or not _in_room(target_cid, room_id):
            return {"ok": False, "reason": "target is not in this room"}

        now_min = _now_min()
        res = fight_law.arm_wrestle(_conn, pid, target_cid, wager, now_min)
        if not res.get("winner"):
            return {"ok": False, "reason": "could not arm-wrestle", **res}
        return {"ok": True, **res}


# ---------------------------------------------------------------------------
# Body routes
# ---------------------------------------------------------------------------

def _body_room_state(cid: str | None) -> tuple[str | None, str, int]:
    """Return `(room_id, state, since_min)` for `cid`'s `LIES_IN` edge."""
    if not cid or _conn is None:
        return None, "", 0
    try:
        from db import bodies  # type: ignore
        bodies.configure(_conn)
        res = _conn.execute(
            "MATCH (c:Character {id: $cid})-[l:LIES_IN]->(r:LocationNode) "
            "RETURN r.id, coalesce(l.state, ''), coalesce(l.since_min, 0) "
            "ORDER BY r.id LIMIT 1",
            {"cid": str(cid)},
        )
        if res.has_next():
            r_id, st, s_min = res.get_next()
            return (str(r_id) if r_id else None), str(st or ""), int(s_min or 0)
    except Exception:
        pass
    return None, "", 0


_OUTDOOR_BODY_TYPES = frozenset({"Settlement", "Village", "Fortification", "Hamlet"})


def _body_reachable(player_room: str | None, body_room: str | None) -> bool:
    """True when the lord can reach a body in `body_room`: same node, OR both
    nodes are outdoor non-Room nodes on the same ground (e.g. a castle town's
    street and its drawn bailey — never a keep Room and the bailey)."""
    if not player_room or not body_room:
        return False
    if body_room == player_room:
        return True
    if _conn is None:
        return False
    try:
        res = _conn.execute(
            "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, coalesce(l.type, '')",
            {"ids": [str(player_room), str(body_room)]},
        )
        types = {}
        while res.has_next():
            nid, ntype = res.get_next()
            types[str(nid)] = str(ntype or "")
        from db import bodies as _bodies_reach
        p_node = str(player_room)
        b_node = str(body_room)
        if types.get(p_node) == "Room":
            plaza_p = _bodies_reach._open_plaza_settlement(_conn, p_node)
            if plaza_p:
                p_node = plaza_p
                types[p_node] = "Settlement"
        if types.get(b_node) == "Room":
            plaza_b = _bodies_reach._open_plaza_settlement(_conn, b_node)
            if plaza_b:
                b_node = plaza_b
                types[b_node] = "Settlement"
        if b_node == p_node:
            return True
        if (types.get(p_node) not in _OUTDOOR_BODY_TYPES
                or types.get(b_node) not in _OUTDOOR_BODY_TYPES):
            return False
        from db import location_chain
        if location_chain.with_each_other(_conn, b_node, p_node):
            return True
        return b_node in _bodies_reach.outdoor_scope_nodes(_conn, p_node)
    except Exception:
        return False


@router.get("/api/body/{cid}/loot")
def get_body_loot(cid: str):
    """Return lootable items on `cid` via `arms.loot_list` (refuses unless the
    body lies in the player's room or shared outdoor ground)."""
    if _conn is None:
        return []
    pid = _player_id()
    player_room = _char_room(pid) if pid else None
    body_room, state, _ = _body_room_state(cid)
    if not _body_reachable(player_room, body_room) or state == "buried":
        return []
    return arms.loot_list(_conn, str(cid or ""))


@router.post("/api/body/{cid}/take")
def post_body_take(cid: str, req: BodyTakeRequest):
    """Take `item_ids` from `cid` to the player via `arms.loot_take` (refuses
    unless the body lies in the player's room or shared outdoor ground)."""
    if _conn is None:
        return {"ok": False, "reason": "database not connected", "taken": []}
    pid = _player_id()
    if not pid:
        return {"ok": False, "reason": "no player found", "taken": []}
    player_room = _char_room(pid)
    body_room, state, _ = _body_room_state(cid)
    if not _body_reachable(player_room, body_room):
        return {"ok": False, "reason": "not_lying_here", "taken": []}
    if state == "buried":
        return {"ok": False, "reason": "buried", "taken": []}
    raw_ids = _field(req, "item_ids", [])
    item_ids = [raw_ids] if isinstance(raw_ids, str) else list(raw_ids or [])
    now_min = _now_min()
    return arms.loot_take(_conn, pid, str(cid or ""), item_ids, now_min=now_min)


@router.post("/api/body/{cid}/carry")
def post_body_carry(cid: str):
    """Move `cid`'s body to the chapel bier at once wherever it lies (refuses
    unless the body lies in the player's room or shared outdoor ground, or if
    no chapel can be found)."""
    if _conn is None or not cid:
        return {"ok": False, "reason": "database not connected"}
    try:
        from db import bodies  # type: ignore
        bodies.configure(_conn)
    except Exception:
        return {"ok": False, "reason": "bodies module unavailable"}

    pid = _player_id()
    player_room = _char_room(pid) if pid else None
    body_room, state, since_min = _body_room_state(cid)
    if not _body_reachable(player_room, body_room):
        return {"ok": False, "reason": "not_lying_here"}
    if state != "fallen":
        return {"ok": False, "reason": "already_on_bier" if state == "bier" else "buried"}

    try:
        now_min = _now_min()
        bier_id, bier_name = bodies.chapel_bier_for_room(_conn, body_room)
        if not bier_id:
            return {"ok": False, "reason": "no chapel found"}
        events: list = []
        bodies._move_to_bier(
            _conn, str(cid), bier_id, bier_name, since_min, now_min, events_out=events
        )
        return {"ok": True, "cid": str(cid), "room_id": bier_id, "events": events}
    except Exception as exc:
        print(f"[body] carry failed for {cid}: {exc}")
        return {"ok": False, "reason": "carry failed"}


# ---------------------------------------------------------------------------
# Physician routes
# ---------------------------------------------------------------------------

def _is_healer_role(roles) -> bool:
    """Who heals when asked: the physician role key, or a Barber-Surgeon exactly. NOT a role
    synonym (household_generator.ROLE_SYNONYMS is read by five callers that check role_key_of for
    truthiness: a synonym would give a town surgeon the castle physician's schedule and staff
    status). A "Physician's Apprentice" does not heal."""
    from db.household_generator import role_key_of
    rl = [str(r).strip().lower() for r in (roles or [])]
    if any("apprentice" in r for r in rl):
        return False
    return bool(role_key_of(roles) == "physician" or "barber-surgeon" in rl)


def _find_physicians_in_room(room_id: str, exclude: str = "") -> list[str]:
    """The healers standing in `room_id` (never `exclude`, the patient), by id."""
    if not room_id or _conn is None:
        return []
    from db import drama_engine as de
    from db import idle_engine as ie

    out: list[str] = []
    # a Fortification only (df415cf: never pass a Settlement/County to _load_roster)
    fort_id = ie.fort_of_room(_conn, room_id)
    if fort_id:
        for m in de._load_roster(_conn, fort_id):
            phys_cid = m.get("cid")
            if (phys_cid and phys_cid != exclude and _is_healer_role(m.get("roles"))
                    and _in_room(phys_cid, room_id)):
                out.append(phys_cid)
    res = _conn.execute(
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles ORDER BY c.id"
    )
    while res.has_next():
        phys_cid, roles = res.get_next()
        if (
            phys_cid
            and phys_cid != exclude
            and phys_cid not in out
            and _is_healer_role(roles)
            and _in_room(phys_cid, room_id)
        ):
            out.append(phys_cid)
    return out


def _find_house_physician(patient_room: str | None, pid: str | None) -> str | None:
    """The lord's own physician to summon: one of the fort the patient lies in, else one who
    serves him. Never a town Barber-Surgeon or a town infirmary's physician (WP-S2: the old
    world-wide rank-2 fallback would have summoned them)."""
    if _conn is None:
        return None
    from db import drama_engine as de
    from db import idle_engine as ie
    from db import location_chain
    from db.household_generator import role_key_of

    # a Fortification only: fight_law._fort_of_room also answers a Settlement, whose "roster" is
    # the whole town
    fort_id = ie.fort_of_room(_conn, patient_room) if patient_room else None
    if not fort_id and pid and patient_room:
        try:
            from db import generate_on_demand as _god_hp
            lk = _god_hp.castle_link(_conn, patient_room)
            if (isinstance(lk, dict) and lk.get("fort_id")
                    and _is_fort_ruler_at_own_seat(pid, str(lk["fort_id"]))[0]):
                fort_id = str(lk["fort_id"])
        except Exception:
            pass
    if fort_id:
        roster = de._load_roster(_conn, fort_id)
        locs = _live_locations() or {}
        phys = ie._house_physician(roster, pid or "", locs)
        if isinstance(phys, dict) and phys.get("cid"):
            return str(phys["cid"])
        for m in roster:
            if m.get("role_key") == "physician" and m.get("cid") and m["cid"] != pid:
                return str(m["cid"])

    res = _conn.execute(
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.serves_cid, '') ORDER BY c.id"
    )
    candidates: list[tuple[int, str]] = []
    while res.has_next():
        cid, roles, serves_cid = res.get_next()
        if not cid or cid == pid or role_key_of(roles) != "physician":
            continue
        p_room = _char_room(cid) or ""
        p_fort = ie.fort_of_room(_conn, p_room) if p_room else None
        rank = None
        if fort_id and p_fort == fort_id:
            rank = 0
        elif (pid and serves_cid == pid and p_room and patient_room
              and (p_room == patient_room
                   or location_chain.with_each_other(_conn, p_room, patient_room))):
            rank = 1
        if rank is not None:
            candidates.append((rank, cid))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][1]


@router.post("/api/physician/tend")
def post_physician_tend(req: PhysicianRequest):
    """A healer in the patient's room (`role_key == 'physician'`, or a Barber-Surgeon) treats each
    condition (`'Wounded'` / `'Ill'`) the patient carries that is not already tended today.

    WP-S2 (Living Towns): the castle's house physician tends FREE, as always. A TOWN healer (an
    infirmary's physician, a Barber-Surgeon) charges `town_services.heal_fee` - 6d for a light
    condition, 12d for a serious one - paid by the LORD to the healer's own purse BEFORE the roll
    and kept if the roll botches; not enough coin refuses with no roll; a visit with nothing left
    to tend today costs nothing and rolls nothing.
    Request {patient_cid (default the lord; or his company / household in his room),
    physician_cid (default his own healer first, then a town one)}. Reply {ok, reason} or {ok,
    physician_cid, patient_cid, results, success, recovered, roll, dc, fee, coin}."""
    if _conn is None:
        return {"ok": False, "reason": "database not connected"}
    from db import earshot, town_services
    with earshot.lord_scope():
        pid = _player_id()
        patient_cid = str(_field(req, "patient_cid", "") or pid or "").strip()
        if not patient_cid:
            return {"ok": False, "reason": "missing patient_cid"}

        patient_room = _char_room(patient_cid)
        if not patient_room:
            return {"ok": False, "reason": "patient location unknown"}
        lord_room = _char_room(pid) if pid else None
        if pid and patient_cid != pid and not _in_room(patient_cid, lord_room):
            return {"ok": False, "reason": "that one is not here with you"}
        if pid and not town_services.patient_allowed(_conn, pid, patient_cid, patient_room):
            return {"ok": False, "reason": "that is not one of your own company to have tended"}

        physicians_here = _find_physicians_in_room(patient_room, exclude=patient_cid)
        if not physicians_here:
            return {"ok": False, "reason": "no physician in the room"}
        asked = str(_field(req, "physician_cid", "") or "").strip()
        if asked:
            if asked not in physicians_here:
                return {"ok": False, "reason": "that healer is not here"}
            physician_cid = asked
        else:
            # his own household healer (free) before a town healer (paid)
            own = [c for c in physicians_here
                   if town_services.is_household_healer(_conn, c, pid, patient_room)]
            physician_cid = (own or physicians_here)[0]

        conds = conditions.conditions_of(_conn, patient_cid)
        if not conds:
            return {"ok": False, "reason": "patient has no condition to tend"}

        now_min = _now_min()
        # Collect distinct condition trait names ("Wounded" / "Ill") present on the patient, and of
        # those only the ones a treatment would still roll for today.
        cond_names: list[str] = []
        seen_any = False
        worst_sev = 0
        for entry in conds:
            if not isinstance(entry, dict):
                continue
            t_name = str(entry.get("trait") or "").strip()
            if t_name not in ("Wounded", "Ill"):
                kind = str((entry.get("cond") or {}).get("kind") or "")
                t_name = "Wounded" if kind == "wound" else "Ill"
            if t_name in ("Wounded", "Ill") and t_name not in cond_names:
                seen_any = True
                if conditions.is_untended_today(_conn, entry, now_min):
                    cond_names.append(t_name)
                    worst_sev = max(worst_sev, conditions._sev_of(entry))

        if not seen_any:
            return {"ok": False, "reason": "patient has no condition to tend"}
        if not cond_names:
            return {"ok": False, "reason": "already tended today"}

        fee = 0
        if pid and not town_services.is_household_healer(_conn, physician_cid, pid, patient_room):
            fee = town_services.heal_fee(worst_sev)
            if purse.balance(_conn, (purse.CHAR, pid)) < fee:
                return {"ok": False, "fee": fee,
                        "reason": f"the healer asks {fee}d and your purse is short"}
            paid = purse.transfer(_conn, (purse.CHAR, pid), (purse.CHAR, physician_cid), fee,
                                  "surgeon's fee")
            if paid != fee:
                return {"ok": False, "fee": fee, "reason": "the healer could not take your coin"}

        results = []
        for cname in cond_names:
            r = physician_engine.treat_patient(_conn, physician_cid, patient_cid, cname, now_min)
            if isinstance(r, dict):
                results.append(r)

        last = results[-1] if results else {}
        return {
            "ok": True,
            "physician_cid": physician_cid,
            "patient_cid": patient_cid,
            "results": results,
            "success": any(bool(r.get("success")) for r in results),
            "recovered": any(bool(r.get("recovered")) for r in results),
            "roll": last.get("roll", 0),
            "dc": last.get("dc", 0),
            "fee": fee,
            "coin": purse.balance(_conn, (purse.CHAR, pid)) if pid else 0,
        }


@router.post("/api/physician/summon")
def post_physician_summon(req: PhysicianRequest):
    """Order the house physician to the patient's room for 60 minutes."""
    if _conn is None:
        return {"ok": False, "reason": "database not connected"}
    pid = _player_id()
    patient_cid = str(_field(req, "patient_cid", "") or pid or "").strip()
    if not patient_cid:
        return {"ok": False, "reason": "missing patient_cid"}

    patient_room = _char_room(patient_cid)
    if not patient_room:
        return {"ok": False, "reason": "patient location unknown"}

    r_res = _conn.execute(
        "MATCH (r:LocationNode {id: $rid}) RETURN coalesce(r.name, '') ORDER BY r.id LIMIT 1",
        {"rid": patient_room},
    )
    room_name = r_res.get_next()[0] if r_res.has_next() else patient_room

    physician_cid = _find_house_physician(patient_room, pid)
    if not physician_cid:
        return {"ok": False, "reason": "no house physician found"}

    from db import idle_engine as ie
    from db import location_chain

    # (P3.4, R-W3 #12) Take the pump gate FIRST: busy refuses honestly and
    # records NO order (a dangling order with no legs is worse than "not now").
    with ie.pump_gate(0.25) as got:
        if not got:
            return {"ok": False, "busy": True, "reason": "busy"}

        now_min = _now_min()
        rec = order_engine.give_order(
            _conn,
            physician_cid,
            "goto",
            patient_room,
            room_name,
            60,
            now_min,
            by_cid=pid,
        )
        ok = isinstance(rec, dict)
        if ok:
            locs = _live_locations()
            if isinstance(locs, dict):
                place = location_chain.fort_of_location(_conn, patient_room)
                if not place and pid and patient_room:
                    try:
                        from db import generate_on_demand as _god_ps
                        lk_ps = _god_ps.castle_link(_conn, patient_room)
                        if (isinstance(lk_ps, dict) and lk_ps.get("fort_id")
                                and _is_fort_ruler_at_own_seat(pid, str(lk_ps["fort_id"]))[0]):
                            place = str(lk_ps["fort_id"])
                    except Exception:
                        pass
                place = place or location_chain.place_of_location(_conn, patient_room) or ""
                n_res = _conn.execute(
                    "MATCH (c:Character {id: $cid}) RETURN coalesce(c.name, '') "
                    "ORDER BY c.id LIMIT 1",
                    {"cid": physician_cid},
                )
                phys_name = (n_res.get_next()[0] if n_res.has_next() else "") or "someone"
                if physician_cid not in locs:
                    p_db = _char_room_db(physician_cid)
                    if p_db:
                        locs[physician_cid] = p_db
                try:
                    # A re-summon from a new room supersedes any walk aimed elsewhere
                    # (incl. leave_building whose transit threshold equals patient_room,
                    # which send_to's existing-dest check at idle_engine:13049 would keep).
                    if ie.goto_dest_of(physician_cid) != patient_room:
                        (ie._notes.get(physician_cid) or {}).pop("goto", None)
                    # HE SENT FOR HER (idle_engine:18932-18940 precedent): the door of
                    # the patient's chamber opens to the summoned physician (privacy-3
                    # solar / night-barred bedchamber) — the same 45-minute grant a
                    # knock or sickbed call earns; thrown bolts and sittings still hold.
                    try:
                        from db import door_locks as _dl_sum
                        _dl_sum._grant(physician_cid, patient_room, int(now_min))
                    except Exception as _dgx:
                        print(f"[physician] no door grant for {phys_name}: {_dgx}")
                    if (ie._barred_cd.get(physician_cid) or (None, 0))[0] == patient_room:
                        ie._barred_cd.pop(physician_cid, None)
                    ie.send_to(
                        _conn, place, physician_cid, phys_name,
                        patient_room, room_name, locs, now_min,
                        why="summoned to tend",
                    )
                    g = (ie._notes.get(physician_cid) or {}).get("goto")
                    if g:
                        g["last_step_min"] = now_min - 1
                        g["last_step_tick"] = ie._pulse_tick["n"] - 1
                        try:
                            ie._advance_gotos(_conn, place, locs, [], pid, [], now_min)
                        except Exception as exc:
                            print(f"[physician] summon first step skipped: {exc}")
                except Exception as exc:
                    print(f"[physician] summon send_to skipped: {exc}")
    return {
        "ok": ok,
        "physician_cid": physician_cid,
        "patient_cid": patient_cid,
        "room_id": patient_room,
        "reason": "" if ok else "order refused",
    }


# ---------------------------------------------------------------------------
# Rest / keep to bed route
# ---------------------------------------------------------------------------

@router.post("/api/rest/keep_bed")
def post_rest_keep_bed(req: KeepBedRequest):
    """Keep to bed for `hours` in the player's own bedchamber (`SLEEPS_AT`)."""

    if _conn is None:
        return {"ok": False, "reason": "database not connected"}
    pid = _player_id()
    if not pid:
        return {"ok": False, "reason": "no player found"}

    hours = int(_field(req, "hours", 0) or 0)
    if hours <= 0:
        return {"ok": False, "reason": "hours must be positive"}
    minutes = min(1440, hours * 60)

    cur_room = _char_room(pid)
    b_res = _conn.execute(
        "MATCH (c:Character {id: $pid})-[:SLEEPS_AT]->(r:LocationNode) "
        "RETURN r.id ORDER BY r.id LIMIT 1",
        {"pid": pid},
    )
    bed_room = b_res.get_next()[0] if b_res.has_next() else None
    if not bed_room or cur_room != bed_room:
        return {"ok": False, "reason": "you must be in your own bedchamber"}

    g_res = _conn.execute("MATCH (g:GameState) RETURN g.current_date, coalesce(g.current_time, 0)")
    if not g_res.has_next():
        return {"ok": False, "reason": "missing game clock"}
    game_date, game_time = g_res.get_next()
    cur_time = int(game_time or 0)
    total_min = cur_time + minutes
    days_added = total_min // 1440
    new_time = total_min % 1440
    new_date = game_date + datetime.timedelta(days=days_added)

    # Reuse the existing bed sleep path (/api/end-scene in main.py when bound to
    # the same connection, else the identical player_needs + world_clock path).
    sleep_resp = None
    m = sys.modules.get("main")
    if (
        m is not None
        and getattr(m, "conn", None) is _conn
        and hasattr(m, "post_end_scene")
        and hasattr(m, "EndSceneRequest")
    ):
        # end-scene notes the bed time itself, BEFORE its jump_to crosses
        # midnight (conditions.daily reads it there).
        sleep_resp = m.post_end_scene(
            m.EndSceneRequest(wake_minute=new_time, forced=True)
        )
    else:
        sleep_events: list = []
        try:
            import player_needs as _pn
            _pn.sleep_fill(_conn, minutes)
        except Exception as exc:
            print(f"[needs] keep_bed sleep_fill skipped: {exc}")
        conditions.note_bed(_conn, pid, minutes, _now_min())  # before the jump
        try:
            import world_clock
            world_clock.jump_to(
                _conn,
                new_date,
                new_time,
                reason="end-scene/sleep",
                events=sleep_events,
            )
        except Exception as exc:
            print(f"[clock] keep_bed jump_to fallback: {exc}")
            _conn.execute(
                "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t, g.current_mode = 'solo'",
                {"d": new_date, "t": new_time},
            )
        try:
            import player_needs as _pn
            _pn.reanchor_energy(_conn)
        except Exception as exc:
            print(f"[needs] keep_bed reanchor skipped: {exc}")


    out = {
        "ok": True,
        "hours": hours,
        "minutes": minutes,
        "room_id": cur_room,
    }
    if isinstance(sleep_resp, dict):
        out.update({k: v for k, v in sleep_resp.items() if k not in out})
    return out
