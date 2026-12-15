"""
Pastimes — occupied waits (deed epic M5): the Wait button learns to DO
something. The player names an activity and a span; one tiny plan call
prices its per-hour drift (or refuses an implausible pairing); the wait
then strides through the REAL tick engine as ever, this engine applying
LLM-free pro-rated drift (with fractional carry so quarter-hour strides
don't starve) and collecting the tick's happenings as notes. The wait can
be interrupted — someone forces a parley, the road intervenes — and it
closes with ONE prose vignette folding the notes in, plus a journal line.

State is a JSON blob in GameState.pastime_state — it survives a restart
mid-wait (the errand engine's live-only dict is the exception, not the
rule). All LLM use: one classifier-slot plan at begin, one dialogue-slot
vignette at end; the per-stride work is pure arithmetic.
"""
import json
import os
import re

from fastapi import APIRouter
from pydantic import BaseModel

try:
    from db.gen_style import AUTHENTIC_PROSE, MATURE_CONTENT
except Exception:
    AUTHENTIC_PROSE, MATURE_CONTENT = "", ""


def _main_module():
    import mainref
    return mainref.live_main()


router = APIRouter()

_conn = None
_ai_client = None


def configure(conn, ai_client=None):
    global _conn, _ai_client
    _conn = conn
    _ai_client = ai_client
    try:
        conn.execute("ALTER TABLE GameState ADD pastime_state STRING DEFAULT ''")
        print("Added GameState.pastime_state column.")
    except Exception:
        pass


def _no_llm():
    return os.environ.get("SOVEREIGN_NO_LLM") == "1"


# ---------------------------------------------------------------------------
# State
def _load(conn):
    res = conn.execute("MATCH (g:GameState) RETURN g.pastime_state")
    raw = res.get_next()[0] if res.has_next() else ""
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _save(conn, blob):
    conn.execute("MATCH (g:GameState) SET g.pastime_state = $s",
                 {"s": json.dumps(blob) if blob else ""})


def active(conn):
    return _load(conn)


def clear(conn):
    _save(conn, None)


# ---------------------------------------------------------------------------
# The plan: what an hour of this activity does to a body. Caps keep the
# model honest — |drift| ≤ 3/hr per stat, and coin NEVER drifts (it moves
# only through real flows).
DRIFT_CAP = 3

_DRIFT_KEYWORDS = [
    (("pray", "psalter", "devotion", "vigil", "mass"), {"piety": 2, "stress": -1}),
    (("read", "study", "scripture", "chronicle", "letters"), {"stress": -1}),
    (("train", "spar", "drill", "practice", "arms", "sword"), {"health": 1, "stress": 1}),
    (("rest", "sleep", "doze", "nap", "abed"), {"health": 2, "stress": -2}),
    (("sew", "weave", "whittle", "carve", "tend", "mend"), {"stress": -1}),
    (("walk", "stroll", "garden"), {"health": 1, "stress": -1}),
]


def _keyword_drift(activity):
    low = (activity or "").lower()
    for keywords, drift in _DRIFT_KEYWORDS:
        if any(k in low for k in keywords):
            return dict(drift)
    return {}


def _clamp_drift(d):
    out = {}
    for k in ("stress", "piety", "health"):
        try:
            v = int(d.get(k, 0) or 0)
        except (TypeError, ValueError):
            v = 0
        if v:
            out[k] = max(-DRIFT_CAP, min(DRIFT_CAP, v))
    return out


_PLAN_SYS = (
    "You are the cold, neutral REFEREE of a grounded medieval life-sim. The player proposes to spend HOURS at one quiet activity, in the place and hour given. Judge two things.\n"
    "PLAUSIBLE: can this activity actually be pursued here and now? Reading needs light; swordplay needs room; sleep needs somewhere to lie. Refuse only what the scene truly forbids — be permissive about ordinary life.\n"
    "DRIFT: what one HOUR of it does to the body and spirit, as small integer shifts per hour on stress (0-100, calm is low), piety (0-100), health (0-100). Range -3 to +3 each; most activities move one or two stats by 1 or 2 and leave the rest at 0. Coin never moves here.\n"
    "Output STRICT JSON only, no prose: {\"plausible\": <true|false>, \"reason\": \"<one short line when implausible, else empty>\", \"drift_per_hour\": {\"stress\": <int>, \"piety\": <int>, \"health\": <int>}}."
)


def plan_pastime(client, activity, scene_block):
    if _no_llm() or client is None:
        return {"plausible": True, "reason": "",
                "drift_per_hour": _keyword_drift(activity)}
    try:
        M = _main_module()
        _extra = {"thinking_budget_tokens": 0}
        if getattr(M, "CLASSIFIER_SLOT_ID", None) is not None:
            _extra["id_slot"] = M.CLASSIFIER_SLOT_ID
        resp = client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": _PLAN_SYS},
                      {"role": "user", "content": f"{scene_block}\nActivity: \"{activity}\"\nJudge."}],
            response_format={"type": "json_object"},
            temperature=0.0, timeout=15.0, max_tokens=96, extra_body=_extra)
        from llm_util import extract_json_block
        data = json.loads(extract_json_block(resp.choices[0].message.content or ""))
        return {"plausible": bool(data.get("plausible", True)),
                "reason": str(data.get("reason") or "").strip(),
                "drift_per_hour": _clamp_drift(data.get("drift_per_hour") or {})}
    except Exception as e:
        print(f"[pastime] plan skipped: {e}")
        return {"plausible": True, "reason": "",
                "drift_per_hour": _keyword_drift(activity)}


def _new_blob(pid, activity, minutes, now_abs, drift, source):
    ekind = None
    try:
        from db import endeavours as _end
        ekind = _end.resolve_pastime_kind(activity)
    except Exception:
        ekind = None
    return {"id": f"pt_{int(now_abs)}", "pid": pid,
            "activity": (activity or "").strip(),
            "started_abs": int(now_abs), "planned_minutes": int(minutes),
            "elapsed": 0, "drift_per_hour": drift, "carry": {},
            "endeavour_kind": ekind, "endeavour_carry_min": 0,
            # notes_at runs in lockstep with notes: the absolute game minute
            # each was noted at (db/when.py). An older blob has none, and its
            # notes simply render unstamped.
            "notes": [], "notes_at": [], "interrupted": None,
            "source": source}


# A night's sleep is the ONE moment in play when the GPU can change hands
# unnoticed: 480 minutes pass and nobody talks to a sleeping lord.
_SLEEP_RE = re.compile(
    r"\b(sleep|sleeping|slept|doze|nap|abed|bed down|lie down|retire)\b", re.I)


def begin_from_deed(conn, pid, activity, minutes, now_abs):
    """The sleep handoff: a deed wanted more time than a scene holds. No
    plan call — the keyword table prices sleep well enough."""
    blob = _new_blob(pid, activity, minutes, now_abs,
                     _keyword_drift(activity), "deed_handoff")
    _save(conn, blob)

    # The painters work while the lord sleeps. This costs NOTHING on a night
    # where he met nobody — the queue is empty and drain_async does not even
    # take a turn. See portrait_engine's GPU contract.
    if _SLEEP_RE.search(activity or "") or int(minutes) >= 300:
        try:
            import portrait_engine
            if portrait_engine.drain_async(conn):
                print("[portraits] the lord sleeps; the painters begin")
        except Exception as e:
            print(f"[portraits] sleep drain not started: {e}")
    return blob


# ---------------------------------------------------------------------------
# The per-stride pass — called by post_tick. Pure arithmetic, no LLM.
def _apply_drift(conn, pid, key, delta):
    if not delta:
        return
    if key == "stress":
        try:
            from db import affect
            affect.feel(conn, pid, stress=int(delta), why="pastime", tag="pastime")
            return
        except Exception:
            pass
    elif key == "piety":
        try:
            from db import religion
            religion.grant_piety(conn, pid, int(delta), reason="pastime")
            return
        except Exception:
            pass
    res = conn.execute(f"MATCH (c:Character {{id: $id}}) RETURN c.{key}", {"id": pid})
    if not res.has_next():
        return
    cur = res.get_next()[0] or 0
    conn.execute(f"MATCH (c:Character {{id: $id}}) SET c.{key} = $v",
                 {"id": pid, "v": max(0, min(100, cur + delta))})


def on_tick(conn, minutes, events, out):
    """Colour the stride: pro-rated drift with fractional carry, notes from
    the tick's events, and the interrupt verdict on `out`."""
    out.setdefault("pastime_interrupt", None)
    blob = _load(conn)
    if not blob:
        return
    carry = blob.get("carry") or {}
    for key, per_hr in (blob.get("drift_per_hour") or {}).items():
        amt = float(carry.get(key, 0.0)) + float(per_hr) * minutes / 60.0
        whole = int(amt)  # toward zero; the remainder carries
        carry[key] = round(amt - whole, 4)
        if whole:
            _apply_drift(conn, blob["pid"], key, whole)
    blob["carry"] = carry
    # Share the ONE endeavours system for recognized pastime kinds (bed/exertion/energy/effort).
    ekind = blob.get("endeavour_kind")
    if ekind:
        cm = int(blob.get("endeavour_carry_min") or 0) + int(minutes)
        hrs, blob["endeavour_carry_min"] = cm // 60, cm % 60
        if hrs > 0:
            try:
                from db import endeavours as _end
                _end.apply_live_unit(conn, blob["pid"], ekind, units=hrs,
                                     skip_stats=set(blob.get("drift_per_hour") or ()),
                                     allow_coin=False)
            except Exception as exc:
                print(f"[pastime] endeavour unit skipped: {exc}")
    blob["elapsed"] = int(blob.get("elapsed", 0)) + int(minutes)
    _note_at = None
    if events and len(blob["notes"]) < 8:
        try:
            from db import drama_engine as _de_nt
            _note_at = _de_nt.now_abs(conn) or None
        except Exception:
            _note_at = None
    for e in list(events or []):
        if len(blob["notes"]) >= 8:
            break
        # Stamped with the minute it was noted (db/when.py); notes_at is
        # padded first so it never falls out of step with an older blob.
        _ats = blob.setdefault("notes_at", [])
        while len(_ats) < len(blob["notes"]):
            _ats.append(None)
        blob["notes"].append(str(e))
        _ats.append(_note_at)

    kind, note = None, ""
    try:
        mres = conn.execute("MATCH (g:GameState) RETURN g.current_mode")
        mode = mres.get_next()[0] if mres.has_next() else "solo"
    except Exception:
        mode = "solo"
    if mode == "parley":
        # An EMPTY parley is no parley: a stale mode flag (a save made
        # mid-conversation, a crashed close) must not break every night's
        # sleep with "Someone would not wait." Members are the truth.
        try:
            if not (_main_module().active_parley_members or set()):
                mode = "solo"
        except Exception:
            pass
    # STEEL IN THE ROOM (Epic C2 part 2): a blade plot's ambush wakes a sleeper
    # into the fight - never kills him asleep. A fight already running (the
    # ambush was sprung earlier this stride) breaks the span the same way.
    # Sleep is read off the activity words: the blob has no "kind" for it.
    ambush = None
    try:
        from db import fight as _fight_pt
        from db import plot_strike as _ps_pt
        if (_fight_pt.current(conn) or {}).get("fight_id") and not (_fight_pt.current(conn) or {}).get("ended"):
            ambush = {"kind": "ambushed", "note": _ps_pt.WAKE_AMBUSH_NOTE}
        elif _SLEEP_RE.search(blob.get("activity") or ""):
            from db import drama_engine as _de_pt
            try:
                _locs_pt = getattr(_main_module(), "character_locations", None)
            except Exception:
                _locs_pt = None
            got = _ps_pt.maybe_trigger_pastime_sleep_ambush(
                conn, blob["pid"], int(_de_pt.now_abs(conn) or 0), locations=_locs_pt)
            if got and got.get("kind") == "ambushed":
                ambush = {"kind": "ambushed", "note": _ps_pt.WAKE_AMBUSH_NOTE}
            if ambush is None and not got:
                # C6: a spy's blade queued against him wakes him the same way, by night only
                _now_pt = int(_de_pt.now_abs(conn) or 0)
                _hr_pt = (_now_pt % 1440) // 60
                if _hr_pt >= 22 or _hr_pt < 5:
                    from db import spy_staff as _ss_pt
                    if _ss_pt.ambush_waiting(conn):
                        _room_pt = (_locs_pt or {}).get(blob["pid"]) or ""
                        _sres = _ss_pt.pop_waking_ambush(conn, blob["pid"], _room_pt, _now_pt,
                                                         locations=_locs_pt)
                        if _sres and _sres.get("ok"):
                            ambush = {"kind": "ambushed", "note": _ps_pt.WAKE_AMBUSH_NOTE}
                if ambush is None:
                    # C8: a traitor's gate stands open on the lord's siege and the storm comes through it
                    from db import war_leaguer as _wl_pt
                    _gev_pt = []
                    _gres = _wl_pt.trigger_betrayed_gate(conn, _now_pt, locations=_locs_pt,
                                                         events_out=_gev_pt)
                    if _gres and _gres.get("ok"):
                        # a plain-storm breach wakes him WITHOUT a fight (kind 'breached': the war bar
                        # holds the hall-doors scene); the gate-fight wake is still 'ambushed'
                        ambush = {"kind": _gres.get("kind") or "ambushed",
                                  "note": _gres.get("note") or _ps_pt.WAKE_AMBUSH_NOTE}
                        # the siege-fall line is kept on the vignette, not lost with the local list
                        # (the wake note itself is the interrupt note, so it is not repeated)
                        for _e_pt in _gev_pt:
                            if _e_pt != _gres.get("note") and len(blob["notes"]) < 8:
                                _na_pt = blob.setdefault("notes_at", [])
                                _na_pt.extend([None] * (len(blob["notes"]) - len(_na_pt)))
                                blob["notes"].append(str(_e_pt))
                                _na_pt.append(_now_pt or None)
            elif got and got.get("blocked") and _ps_pt.BLOCKED_DOOR_NOTE not in blob["notes"]:
                # the bolt held: noted for the vignette, nobody wakes into a fight
                blob.setdefault("notes_at", []).extend([None] * (len(blob["notes"]) - len(blob.get("notes_at") or [])))
                blob["notes"].append(_ps_pt.BLOCKED_DOOR_NOTE)
                blob["notes_at"].append(_note_at)
    except Exception as exc:
        print(f"[pastime] ambush check skipped: {exc}")

    if ambush:
        kind, note = ambush["kind"], ambush["note"]
    elif mode == "parley":
        kind, note = "confronted", "Someone would not wait."
    elif out.get("journey_interrupt"):
        kind, note = "journey", "The road has its own ideas."
    elif blob["elapsed"] >= blob["planned_minutes"]:
        kind = "complete"
    if kind:
        blob["interrupted"] = None if kind == "complete" else kind
        out["pastime_interrupt"] = {"kind": kind, "note": note}
    _save(conn, blob)


# ---------------------------------------------------------------------------
# The vignette — one prose call closing the hours.
_VIGNETTE_SYS = (
    "You are the narrator of an immersive, historically grounded medieval life simulator set in England, in the year 1066.\n"
    "The player spent HOURS at one quiet activity. Write the vignette of those hours: 2-5 sentences, second person ('you'), past-tinged present, concrete and sensory, in the plain register of the age.\n"
    + AUTHENTIC_PROSE + "\n"
    + MATURE_CONTENT + "\n"
    "Fold in the happenings listed (if any) as things noticed at the edge of attention. If the span was interrupted, end mid-motion — the world pulled the player away. Output ONLY the vignette prose, no JSON, no headers."
)


def _note_lines(blob):
    """The span's happenings, each at the clock it was noted (db/when.py):
    `- (10:40 PM) note`. A day header goes before the first note of each day
    only when the span crosses midnight; a note with no stamp (an older blob)
    stands as it always did."""
    from db import when as _when
    notes = list(blob.get("notes") or [])
    ats = list(blob.get("notes_at") or [])
    ats += [None] * (len(notes) - len(ats))
    try:
        start = int(blob.get("started_abs") or 0)
        end = start + int(blob.get("elapsed") or 0)
        crosses = start > 0 and (start // 1440) != (end // 1440)
    except (TypeError, ValueError):
        crosses = False
    out, header_day = [], None
    for note, at in zip(notes, ats):
        if at is None:
            out.append(f"- {note}")
            continue
        at = int(at)
        if crosses and at // 1440 != header_day:
            out.append(_when.date_header(at))
            header_day = at // 1440
        out.append(f"- ({_when.clock(at)}) {note}")
    return out


def _vignette(client, blob, scene_block, interrupted):
    hours = max(1, round(int(blob.get("elapsed", 0)) / 60))
    if _no_llm() or client is None:
        return (f"The hours are given over — \"{blob['activity'] or 'idleness'}\" — "
                f"and the light moves along the wall while the world goes about "
                f"its business around you.")
    notes = "\n".join(_note_lines(blob)) or "- (a quiet spell)"
    user = (f"{scene_block}\n"
            f"Activity: \"{blob['activity']}\"\n"
            f"Span: about {hours} hour{'s' if hours != 1 else ''}."
            f"{' INTERRUPTED — it did not run its course.' if interrupted else ''}\n"
            f"Happenings during the span:\n{notes}\n\nWrite the vignette.")
    try:
        resp = client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": _VIGNETTE_SYS},
                      {"role": "user", "content": user}],
            temperature=0.8, max_tokens=220, timeout=30.0,
            extra_body={"thinking_budget_tokens": 0})
        text = (resp.choices[0].message.content or "").strip()
        return text or f"The hours pass at {blob['activity']}."
    except Exception as e:
        print(f"[pastime] vignette skipped: {e}")
        return f"The hours pass at {blob['activity']}."


# ---------------------------------------------------------------------------
# Endpoints
class PastimeBeginRequest(BaseModel):
    activity: str
    minutes: int


class PastimeEndRequest(BaseModel):
    interrupted: bool = False


@router.post("/api/pastime/begin")
def post_pastime_begin(req: PastimeBeginRequest):
    import scene_context
    from db import drama_engine as _de
    M = _main_module()
    activity = (req.activity or "").strip()
    if not activity:
        return {"ok": False, "reason": "Doing nothing is just waiting."}
    player, _npcs = M.fetch_characters(_conn)
    scene = scene_context.build_scene_context(_conn, player, M.character_locations)
    scene_block = scene_context.scene_prompt_block(scene, player)
    plan = plan_pastime(_ai_client, activity, scene_block)
    if not plan["plausible"]:
        return {"ok": False, "reason": plan["reason"] or "Not here, and not now."}
    blob = _new_blob(player["id"], activity, max(1, int(req.minutes)),
                     _de.now_abs(_conn), plan["drift_per_hour"], "player")
    _save(_conn, blob)
    return {"ok": True, "pastime": blob}


@router.post("/api/pastime/end")
def post_pastime_end(req: PastimeEndRequest):
    import scene_context
    M = _main_module()
    blob = _load(_conn)
    if not blob:
        return {"ok": True, "vignette": None, "idle": True}
    player, _npcs = M.fetch_characters(_conn)
    scene = scene_context.build_scene_context(_conn, player, M.character_locations)
    scene_block = scene_context.scene_prompt_block(scene, player)
    vignette = _vignette(_ai_client, blob, scene_block,
                         req.interrupted or bool(blob.get("interrupted")))
    hours = max(1, round(int(blob.get("elapsed", 0)) / 60))
    try:
        import player_api
        player_api._write_player_memory(
            blob["pid"],
            f"Spent {hours} hour{'s' if hours != 1 else ''} — {blob['activity']}.",
            dedup_key=blob["id"])
    except Exception as e:
        print(f"[pastime] journal skipped: {e}")
    clear(_conn)
    # The morning valet (valet epic): a night's sleep just ended — if it is
    # morning and the lord woke in his own bed, the page slips in with
    # washing water. Staged HERE, after the blob clears, so the greeting
    # can never race the wake vignette the client is about to show.
    try:
        from db import valet_engine
        valet_engine.on_pastime_end(_conn, blob)
    except Exception as e:
        print(f"[valet] morning hook skipped: {e}")
    return {"ok": True, "vignette": vignette, "elapsed": blob.get("elapsed", 0),
            "activity": blob.get("activity", "")}
