"""The handshake — a deed of two bodies, settled (deed channel A2).

docs/deed_channel_contract.md is the law. A handshake is OFFERED (the
player's `offer` token, an NPC's `offer` act) and ANSWERED in the answerer's
own turn: an NPC through the grammar's required `reply_to_offer`, the player
through a `take` / `decline` token. There is NO separate consent checker in a
talk — contact_engine.consent_mechanical answers only for a soul outside
anyone's turn (an NPC's offer at a bystander who is not in the talk).

This module owns what happens once the answer is known — ONE settle for
every direction (player -> NPC, NPC -> player, NPC -> NPC):

  hug          plays for the one turn and releases itself (no held bind)
  embrace, kiss, dance, hold_hands   idle_engine.begin_pose, lasting
  arm          the non-player walks at the player's side (the follow note,
               abreast), as the reach lane always did
  lie_beside   the mover takes the FREE place of the bed the other lies on,
               through act_engine.perform_act (slot-exact, idempotent), and
               only then the lasting bind; no free place refuses cleanly

INTIMACY IS A LAYER ON A BIND (the user's design change, 2026-09-27):

  be_intimate  sets `intimate` on the bind the pair already share (the pose
               stays — embrace, kiss, a lap, lying...), or, when they share
               none, begins an EMBRACE that is intimate. No bed, no child.
               When intimacy BEGINS (once per pair per talk — `begun`):
               every effect the Reckoning's `intimacy` key used to apply
               (Frustrated off both, last_intimacy_min stamped, love/social/
               ease filled "an intimacy shared" (no bed needed; bug 11-15)).
  lie_together THE CHILD DEED, offered only inside an intimate bind — or,
               when intimate scenes fade to black, any bind the two share
               (lie_together_open, the one gate) — else refused,
               `not_intimate`. Both lie on one bed (pair_bed_plan:
               the bed one already lies on, else a free two-place bed in the
               room; none -> the declined `no_bed` deed), the bind stays
               intimate (variant `lying`), and the conception roll runs —
               the player's through lifecycle_engine.attempt_conception
               exactly as the bed referee called it, once per partner per
               talk; between two NPCs through lifecycle_engine.consummate.
               `lie_with` is its legacy alias (contact_engine.LEGACY_WHATS).

CONSENSUAL FEEDING (vampires R6, 2026-09-29):

  offer_neck   a mortal offers their throat to a vampire they KNOW is one;
  ask_drink    a vampire asks a mortal. The one gate is feeding_open; an
               accepted one is settled by crime_actions.bite(willing=True,
               kind="drain") at the head of settle, before any pose — no
               hold is begun. Declined: nothing.

An accepted be_intimate or lie_together makes the pair lovers (db/lovers.py),
with the married/concubine and minor rules: intimacy and lovers are server
actions on typed deeds, never read from prose (the reckoning no longer elevates
lovers).

GIFTS ARE OFFERS (user, 2026-10-25): the player's `give` (coin, `amount`) and
`give_item` (a carried thing, `item_id`) chips ride this same pipeline as two
more offer kinds - they arm a reach, the soul answers in her own turn through
`reply_to_offer`, and the coin or the thing moves ONLY on an accept
(_settle_gift: the purse / the satchel is re-checked then, and a gift the
lord can no longer make fails and says so). They are not deeds of two bodies:
no pose, no hold, no romantic fence (see walk, the other offer that is not a
*_WHATS verb).

Pending NPC -> NPC offers (the target is a member of the talk) wait on the
session for the target's own next turn (`pending_offers`), where the deed
menu's `offer_to_me` makes the grammar require the answer.
"""

# How many resolved turns an NPC's offer at another member may wait for that
# member to take the floor before it lapses unanswered.
OFFER_WAIT_TURNS = 3

import time as _time

# bf1107 A-CONCEIVE-2: the player's last conception roll {partner, t}, noted
# by conceive() so bind_gate.debug_conceived can report a FAILED roll too.
_LAST_PLAYER_ROLL = None


def pop_player_roll(max_age=30.0):
    """-> the player's last roll note ({partner, t}) if fresh, and forget it."""
    global _LAST_PLAYER_ROLL
    note, _LAST_PLAYER_ROLL = _LAST_PLAYER_ROLL, None
    if note and _time.monotonic() - note["t"] <= max_age:
        return note
    return None


def _ce():
    from db import contact_engine
    return contact_engine


def _strip(line):
    return (line or "").strip().strip("*").strip()


def deed(who, line, style):
    """One entry of a turn's `deeds` list (the wire): {who, text, style}."""
    return {"who": who, "text": _strip(line), "style": style}


# ---------------------------------------------------------------------------
# The bed
# ---------------------------------------------------------------------------

def _lies_on(conn, cid, now_min):
    """-> (room, asset id, slot, record) if `cid` lies on a furnishing now,
    else None."""
    from db import pose_book, posture
    try:
        rec = pose_book.get(conn, cid, now_min)
    except Exception:
        rec = None
    if not rec:
        # bf1107 A-STATE-2 (user: "the NPC keeps offering the bed ... even
        # though we already are"): the book may hold nothing for a body the
        # prompt and the screen both show abed (a mid-scene stance or acted
        # lie, a schedule rest). The ONE resolver (body_truth) is what the
        # prompt's YOUR BODY line reads, so ask it before saying "neither of
        # them is lying down".
        return _lies_on_by_truth(conn, cid, now_min)
    base, slot = pose_book.split_slot(rec.get("station"))
    if not base:
        return None
    verb = rec.get("verb")
    lying = (verb == "lie"
             or (not verb and posture.furniture_kind(rec.get("name")) == "rest"))
    if not lying:
        return None
    return rec.get("room"), base, slot, rec


def _schedule_activity(conn, cid, now_min):
    """The soul's schedule activity as the room roster reads it (castle time,
    else the rota where she stands at her post), or None. bf1107 FX1 (Argon
    A-STATE-2): body_truth with no activity can never see a schedule rest.
    Read-only; fail-soft."""
    try:
        import mainref
        M = mainref.live_main()
        from db import drama_engine as _de
        from db.schedule_model import resolve_schedule
        r = conn.execute("MATCH (c:Character {id: $id}) RETURN c.roles",
                         {"id": cid})
        roles = list(r.get_next()[0] or []) if r.has_next() else []
        ct = M.castle_time_activity(conn, cid, roles,
                                    _de.date_of_abs(now_min),
                                    (now_min % 1440) // 60)
        if ct:
            return ct
        sched = resolve_schedule(conn, cid)
        if sched and (not sched.get("node")
                      or M.move_engine.at_scheduled_post(cid, sched)):
            return sched.get("activity")
    except Exception:
        pass
    return None


def _lies_on_by_truth(conn, cid, now_min, _partner=True):
    """_lies_on's fallback: body_truth's answer (the resolver the prompt's
    body lines read) when the pose book has no record. -> the same
    (room, asset id, slot, record) shape, or None. Read-only; fail-soft."""
    from db import pose_book, body_truth
    try:
        # The lord's body is the book's alone (his acted pose and persisted
        # station are the screen's business: a stale one made a full bed read
        # as "he lies on it" - handshake_probe 3e/3f).
        r = conn.execute("MATCH (c:Character {id: $id}) RETURN c.roles",
                         {"id": cid})
        if r.has_next() and "Player" in (r.get_next()[0] or []):
            return None
    except Exception:
        pass
    try:
        t = body_truth.body_truth(
            conn, cid, now_min=now_min,
            activity=_schedule_activity(conn, cid, now_min))
    except Exception:
        t = None
    if not t or (t.get("posture") or t.get("kind")) != "rest" \
            or not t.get("station_id"):
        # bf1107 FX1 (Argon A-STATE-2): still no bed of her own - but one
        # held in an intimate / coupling hold with a soul abed shares that
        # bed (non-recursive: the partner's own truth only).
        if _partner:
            try:
                from db import idle_engine as _ie
                _h = _ie.pose_of(cid) or {}
                if (_h.get("nature") or "") in ("intimate", "coupling"):
                    for _pp in _h.get("partners") or []:
                        if _pp != cid:
                            _got = _lies_on_by_truth(conn, _pp, now_min,
                                                     _partner=False)
                            if _got:
                                return _got
            except Exception:
                pass
        return None
    # Not the player's persisted legacy station (source player_pose): his
    # body is the book's alone, and a stale store once made a full bed read
    # as "he lies on it" (handshake_probe 3e/3f).
    if t.get("source") not in ("act", "stance", "schedule", "assigned"):
        return None
    # A soul in a live hold is where the hold has her, not where her timetable
    # would lay her: a hold abed is booked (the book answers before this
    # fallback), so a schedule's "Resting" must not put a standing embrace on
    # the lord's bed (scene_consent 6e/6f on the holloway testbed).
    if t.get("source") in ("schedule", "assigned"):
        try:
            from db import idle_engine as _ie_h
            if _ie_h.pose_of(cid):
                return None
        except Exception:
            pass
    sid = t.get("station_id")
    base, slot = pose_book.split_slot(sid)
    if not base:
        return None
    room = None
    try:
        import mainref
        room = (getattr(mainref.live_main(), "character_locations", None)
                or {}).get(cid)
    except Exception:
        room = None
    rec = {"station": sid, "verb": "lie", "room": room,
           "name": t.get("furniture_name") or t.get("furniture")}
    return room, base, slot, rec


def _lies_on_floor(conn, cid, now_min):
    """-> (room, ground noun or None, record) if `cid` lies on the bare
    floor/ground now (a pose_book floor hold, verb lie), else None. chip
    audit 2026-10-12: _lies_on knows furnishings only, so a soul lying on the
    floor made bed_plan say 'neither of them is lying down'."""
    from db import pose_book
    try:
        rec = pose_book.get(conn, cid, now_min)
    except Exception:
        rec = None
    if rec and pose_book.is_floor_hold(rec) and rec.get("verb") == "lie":
        return rec.get("room"), rec.get("ground"), rec
    return None


def _floor_noun(conn, room, ground):
    """The noun a floor lie is taken on in `room` - the room's own
    (act_engine.ground_for), None where no body may take the ground (the
    riding column)."""
    import act_engine
    try:
        return act_engine.ground_for(conn, room, ground or "floor")
    except Exception:
        return None


def bed_plan(conn, answerer_cid, offerer_cid, now_min, locations,
             pair_ok=True):
    """Where the two will lie. The ANSWERER's bed first (the player's offer
    names the soul abed: he takes the free place beside her), else the
    offerer's (an NPC abed who asks the player to come to her).

    -> {"ok": True, "mover", "anchor", "room", "asset", "slot"} or
       {"ok": False, "why": "no_bed"|"full", "anchor": cid|None}.
    An anchor lying on the bare FLOOR gives a FLOOR plan: asset and slot
    None, `floor` the noun ("floor" | "ground") the mover lies down on."""
    import act_engine
    from db import pose_book, posture
    full_anchor = None
    for anchor, mover in ((answerer_cid, offerer_cid),
                          (offerer_cid, answerer_cid)):
        got = _lies_on(conn, anchor, now_min)
        if not got:
            fl = _lies_on_floor(conn, anchor, now_min)
            _fn = (_floor_noun(conn, fl[0], fl[1]) if fl else None)
            if fl and _fn and (locations or {}).get(mover) == fl[0]:
                return {"ok": True, "mover": mover, "anchor": anchor,
                        "room": fl[0], "asset": None, "slot": None,
                        "floor": _fn}
            continue
        room, base, _slot, _rec = got
        if (locations or {}).get(mover) != room:
            continue
        try:
            assets = act_engine.affordances_for(conn, room).get("assets") or []
        except Exception:
            assets = []
        asset = next((a for a in assets if a.get("id") == base), None)
        if asset is None or asset.get("rolled") is True:
            continue        # a rolled mat anchors nothing (as the pair loop below)
        occ = pose_book.occupants(conn, room, now_min).get(base, ())
        mine = [s for c, s in occ if c == mover]
        if mine and mine[0]:
            # Already on this bed: keep his own place (perform_act makes a
            # sitting body lie, and a lying one is a no-op).
            return {"ok": True, "mover": mover, "anchor": anchor,
                    "room": room, "asset": asset, "slot": mine[0]}
        taken = {s for c, s in occ}
        free = [s for s in posture.slots_for(asset.get("name") or "")
                if s and s not in taken]
        if free:
            return {"ok": True, "mover": mover, "anchor": anchor,
                    "room": room, "asset": asset, "slot": free[0]}
        full_anchor = full_anchor or anchor
    # bf1107 B-SCENE-1 (user reports: "lie_beside refused by the room:
    # no_bed" between two who stood in an embrace): neither body is abed, but
    # a pair that HOLDS each other may take a free bed in their room together
    # - it must have TWO free places, and BOTH bodies are placed (`also`).
    if pair_ok and not full_anchor:
        try:
            room = (locations or {}).get(answerer_cid)
            # bf1107c: no hold required any more - the offer was accepted, and
            # with the floor fallback below an unheld pair would otherwise lie
            # on the floor beside a free bed. A free bed always wins.
            if room and (locations or {}).get(offerer_cid) == room:
                assets = act_engine.affordances_for(conn, room).get(
                    "assets") or []
                occ = pose_book.occupants(conn, room, now_min)
                for asset in sorted(assets, key=lambda x: str(x.get("id"))):
                    if posture.furniture_kind(asset.get("name")) != "rest":
                        continue
                    # A corded roll serves nobody (act_engine refuses a lie on
                    # it): skip it here, or a rolled pallet sorting before the
                    # lord's bed refused the whole lie_beside (report
                    # 20261117-015748).
                    if asset.get("rolled") is True:
                        continue
                    taken = {s for c, s in occ.get(asset.get("id"), ())
                             if c not in (answerer_cid, offerer_cid)}
                    free = [s for s in posture.slots_for(asset.get("name") or "")
                            if s and s not in taken]
                    if len(free) >= 2:
                        return {"ok": True, "mover": offerer_cid,
                                "anchor": answerer_cid, "room": room,
                                "asset": asset, "slot": free[0],
                                "also": {"mover": answerer_cid,
                                         "slot": free[1]}}
        except Exception as exc:
            print(f"[handshake] pair bed search skipped: {exc}")
        # bf1107c M1 (user 11-07: lie_beside refused 'no_bed' for a pair who
        # stood in an embrace in a room with no free bed): a free bed (above)
        # is still preferred; with none, the two lie down together on the
        # floor where they stand - BOTH bodies placed (`also`), the same
        # floor noun the room gives a floor lie.
        try:
            room = (locations or {}).get(answerer_cid)
            if room and (locations or {}).get(offerer_cid) == room:
                _fn2 = _floor_noun(conn, room, "floor")
                if _fn2:
                    return {"ok": True, "mover": offerer_cid,
                            "anchor": answerer_cid, "room": room,
                            "asset": None, "slot": None, "floor": _fn2,
                            "also": {"mover": answerer_cid, "slot": None}}
        except Exception as exc:
            print(f"[handshake] pair floor lie skipped: {exc}")
    return {"ok": False, "why": "full" if full_anchor else "no_bed",
            "anchor": full_anchor or answerer_cid}


def _to_the_bed(conn, plan, bodies, sess=None):
    """The mover lies down on the planned place. -> perform_act's result.
    `bind_check=False`: the bed move IS the handshake's doing — the bind
    table (db/bind_gate) governs changes to a hold, not its making."""
    import act_engine
    mover = bodies.get(plan["mover"]) or {"id": plan["mover"], "roles": []}
    if plan.get("floor"):
        # The bare floor: no furnishing, a floor hold carrying the noun
        # (the same call the deed menu's ground station makes).
        return act_engine.perform_act(
            conn, mover, "lie", target=None, in_parley=True,
            source="bracket", sess=sess, bind_check=False,
            ground=plan["floor"])
    return act_engine.perform_act(
        conn, mover, "lie", target=plan["asset"], in_parley=True,
        source="bracket", sess=sess, slot=plan["slot"], bind_check=False)


def pair_bed_plan(conn, a_cid, b_cid, now_min, locations):
    """Where two will lie TOGETHER (lie_together). The bed one of them
    already lies on (bed_plan, `b` first) — else a two-place bed in their
    room with both places free.

    -> {"ok": True, "moves": [{"mover", "asset", "slot", "room"}]} (empty
       when both already lie on one bed) or {"ok": False, "why", "anchor"}"""
    import act_engine
    from db import pose_book, posture
    la = _lies_on(conn, a_cid, now_min)
    lb = _lies_on(conn, b_cid, now_min)
    if la and lb and la[1] == lb[1]:
        return {"ok": True, "moves": []}
    fa = _lies_on_floor(conn, a_cid, now_min)
    fb = _lies_on_floor(conn, b_cid, now_min)
    if fa and fb and fa[0] == fb[0]:
        return {"ok": True, "moves": []}
    got = bed_plan(conn, b_cid, a_cid, now_min, locations, pair_ok=False)
    if got.get("ok"):
        return {"ok": True, "moves": [{"mover": got["mover"],
                                       "asset": got["asset"],
                                       "slot": got["slot"],
                                       "room": got["room"],
                                       "floor": got.get("floor")}]}
    if got.get("why") == "full":
        return got
    room = (locations or {}).get(a_cid)
    if not room or (locations or {}).get(b_cid) != room:
        return {"ok": False, "why": "no_bed", "anchor": b_cid}
    try:
        assets = act_engine.affordances_for(conn, room).get("assets") or []
    except Exception:
        assets = []
    occ = pose_book.occupants(conn, room, now_min)
    for asset in sorted(assets, key=lambda x: str(x.get("id"))):
        if posture.furniture_kind(asset.get("name")) != "rest":
            continue
        if asset.get("rolled") is True:     # a corded roll serves nobody (as in bed_plan)
            continue
        slots = [s for s in posture.slots_for(asset.get("name") or "") if s]
        taken = {s for c, s in occ.get(asset.get("id"), ())
                 if c not in (a_cid, b_cid)}
        free = [s for s in slots if s not in taken]
        if len(free) >= 2:
            return {"ok": True, "moves": [
                {"mover": a_cid, "asset": asset, "slot": free[0],
                 "room": room},
                {"mover": b_cid, "asset": asset, "slot": free[1],
                 "room": room}]}
    # chip audit 2026-10-12: no free two-place bed - lying on the floor is a
    # thing (user): both lie down on the bare floor of the room.
    noun = _floor_noun(conn, room, None)
    if noun and not (la or lb):
        return {"ok": True, "moves": [
            {"mover": a_cid, "asset": None, "slot": None, "room": room,
             "floor": noun},
            {"mover": b_cid, "asset": None, "slot": None, "room": room,
             "floor": noun}]}
    return {"ok": False, "why": "no_bed", "anchor": b_cid}


def shared_bind(a_cid, b_cid):
    """The hold `a` and `b` are in TOGETHER (idle_engine.pose_of shape), or
    None."""
    from db import idle_engine as _ie
    try:
        p = _ie.pose_of(a_cid)
    except Exception:
        p = None
    if p and b_cid in (p.get("partners") or []):
        return p
    return None


def is_intimate_pair(a_cid, b_cid):
    """True when a and b share an INTIMATE hold (the child deed's gate)."""
    p = shared_bind(a_cid, b_cid)
    return bool(p and p.get("intimate"))


# ---------------------------------------------------------------------------
# THE CHILD DEED'S GATE — the one door (lie-fade, 2026-09-28)
# ---------------------------------------------------------------------------
# Is `lie_together` open to a pair? Every site reads THIS: the deed menu's
# offer enum (an NPC's grammar), the lord's pair payload (the Offer drawer's
# tile), the two pre-gates (main's player chip, parley_turn's NPC offer) and
# the settle itself.
#
#   play  only inside an INTIMATE hold (the rule as it always was).
#   fade  inside ANY hold the two share that intimacy may lie on (embrace,
#         kiss, dance, hold_hands, lying beside... — not an arm walk, which
#         be_intimate itself would replace with an embrace). Under fade (the
#         default) an accepted be_intimate fades and ENDS the hold
#         (db/fade_flow), so an intimate bind never survives to be seen; the
#         faded hour tells the build-up. Never from no hold at all: a
#         standing start still needs an embrace or the like first.

def intimacy_mode(m=None):
    """'fade' | 'play' — the intimate-scenes setting, read off the main
    module `m` (default: the live one) through fade_flow.mode, the setting's
    one reader (fade when there is no main or it cannot say)."""
    from db import fade_flow
    if m is None:
        try:
            import mainref
            m = mainref.live_main()
        except Exception:
            m = None
    return fade_flow.mode(m)


def opposite_sex(conn, a_cid, b_cid):
    """True when exactly one of the two is Female (the conception path's own
    read: lifecycle_engine.coupling_man). bf1107c M1. A read that throws, or
    a soul not found, is False (intercourse is not offered)."""
    try:
        from db import lifecycle_engine as _le
        return _le.coupling_man(conn, a_cid, b_cid) is not None
    except Exception:
        return False


def lie_together_open(held_bind, mode=None):
    """True when the child deed is open inside `held_bind` (idle_engine.
    pose_of shape: the hold the pair share, or None). `mode` 'fade' | 'play';
    None reads the live setting (intimacy_mode)."""
    if not held_bind:
        return False
    if mode not in ("fade", "play"):
        mode = intimacy_mode()
    if mode == "play":
        return bool(held_bind.get("intimate"))
    return held_bind.get("verb") in _ie_bind_verbs()


def lie_together_open_between(a_cid, b_cid, mode=None):
    """lie_together_open for the hold `a` and `b` share (shared_bind)."""
    return lie_together_open(shared_bind(a_cid, b_cid), mode)


def begin_intimacy(conn, a_cid, b_cid, now_min, begun=None):
    """Intimacy BEGINS between a and b: its effects, once per pair per talk
    (`begun` is the talk's set; None = always). -> True when they fired."""
    key = "|".join(sorted((a_cid, b_cid)))
    if begun is not None:
        if key in begun:
            return False
        begun.add(key)
    intimate_effects(conn, a_cid, b_cid, now_min)
    return True


# ---------------------------------------------------------------------------
# The intimate deeds
# ---------------------------------------------------------------------------

def intimate_effects(conn, a_cid, b_cid, now_min):
    """Everything the Reckoning's `intimacy` key used to apply, for both."""
    try:
        from db import temp_traits_engine as _tte
        for who in (a_cid, b_cid):
            _tte.remove_temp_trait(conn, who, "Frustrated")
            conn.execute("MATCH (c:Character {id: $cid}) "
                         "SET c.last_intimacy_min = $now",
                         {"cid": who, "now": now_min})
    except Exception as exc:
        print(f"[handshake] intimacy traits skipped: {exc}")
    try:
        from db import needs as _needs
        for who in (a_cid, b_cid):
            _needs.fill(conn, who, now_min, why="an intimacy shared", love=60,
                        social=15, ease=20)
    except Exception as exc:
        print(f"[handshake] intimacy fill skipped: {exc}")
    try:
        from db import wardrobe as _ward_int
        for who in (a_cid, b_cid):
            _ward_int.stain_worn_garment(conn, who, "intimacy", int(now_min or 0),
                                         clothed_only=True)
    except Exception as exc:
        print(f"[handshake] intimacy stain skipped: {exc}")


def conceive(conn, a_cid, b_cid, now_min, player_id, rolled, tag="handshake",
             factor=1.0):
    """The one roll at a child for an accepted `lie_together`.

    With the player: exactly the bed referee's call (player first, the
    partner second, PLAYER_ACT_P, allow_player), ONCE per partner per talk
    (`rolled` is the session's bed_rolled_with). Between two NPCs:
    lifecycle_engine.consummate, once per pair per talk. `factor` scales the
    act's probability (a coupling's WITHDRAW: WITHDRAW_CONCEPTION_FACTOR),
    and a scaled roll is seeded apart (`|withdraw`). -> mother's cid or
    None."""
    _sfx = "" if factor == 1.0 else "|withdraw"
    from db import lifecycle_engine as _lc
    if player_id and player_id in (a_cid, b_cid):
        partner = b_cid if a_cid == player_id else a_cid
        if rolled is not None and partner in rolled:
            print(f"[{tag}] conception already rolled with {partner} this talk")
            return None
        if rolled is not None:
            rolled.add(partner)   # the act is spent, roll or no
        try:
            from db import deeds
            # conceive() holds no room; the deed converges per pair and hour
            # with the seers' record (eyeshot), which knows the room.
            deeds.record_intimacy(conn, player_id, partner, place_id="",
                                  minute=now_min)
        except Exception as exc:
            print(f"[deeds] intimacy deed skipped: {exc}")
        got = _lc.attempt_conception(
            conn, player_id, partner, now_min // 1440,
            _lc.PLAYER_ACT_P * factor,
            f"act|{partner}|{player_id}|{now_min}{_sfx}", allow_player=True)
        print(f"[{tag}] they lay together — "
              + (f"a child is got ({got})" if got else "no child came of it"))
        # bf1107 A-CONCEIVE-2: remember that the dice were thrown, so the
        # debug line can say "no child came of it" on a failed roll too.
        global _LAST_PLAYER_ROLL
        # `got` too: a payload that never heard the roll's answer reads it here.
        _LAST_PLAYER_ROLL = {"partner": partner, "t": _time.monotonic(),
                             "got": got}
        return got
    key = "|".join(sorted((a_cid, b_cid)))
    if rolled is not None and key in rolled:
        return None
    if rolled is not None:
        rolled.add(key)
    return _lc.consummate(conn, a_cid, b_cid,
                          f"handshake|{key}|{now_min}{_sfx}",
                          p=_lc.CONSUMMATION_P * factor)


# ---------------------------------------------------------------------------
# The settle
# ---------------------------------------------------------------------------

_STANDING_HOLDS = ("embrace", "kiss", "dance", "hold_hands", "hug")


def _walkers_off_furniture(conn, verb, a_id, b_id, now_min, locations,
                           player_id):
    """BODY AUTHORITY (P1b): the server's book follows the client's walk. In
    a STANDING hold the who-moves law has the one NOT truly seated/lying walk
    to the other (the offerer first when neither is); a hug is taken
    standing, so both leave their seats unless they share one furnishing.
    bed-council B1.5 (one sit/stand law): a dance stands both; two down on
    ONE bench or bed (or lying together on the floor) stay, on two
    furnishings both rise; a kiss or embrace with one down and one standing
    depends who starts it (user 12-02): the stander comes down beside her
    (or kneels), the one down rises (hands held: the stander comes to her).
    A walker books `hold_floor(stand)`, so her old chair is free on the
    server. Fail-soft; the player is not in the book. -> the bodies the client must stage (bind_gate's
    `moved` shape: who came down, knelt or rose), [] when none."""
    try:
        from db import pose_book
        recs = {c: pose_book.peek(conn, c, now_min) or {}
                for c in (a_id, b_id)}
        from db import posture
        # The client's seatedOrLying: a schedule seat/bed (verb None on a
        # furnishing), a chosen sit/lie - on furniture or the bare floor.
        seated = {c: (posture.ACT_STANCES.get(r.get("verb")) if r.get("verb")
                      else (posture.furniture_kind(r.get("name"))
                            if r.get("station") else None))
                  in ("seat", "rest") for c, r in recs.items()}
        bases = [pose_book.split_slot(r.get("station"))[0]
                 if r.get("station") else "" for r in recs.values()]
        lying = {c: posture.ACT_STANCES.get(r.get("verb")) == "rest"
                 if r.get("verb") else (posture.furniture_kind(r.get("name"))
                                        == "rest" if r.get("station") else False)
                 for c, r in recs.items()}
        one_place = bool(bases[0]) and bases[0] == bases[1]
        rose = []
        if verb in ("hug", "dance", "arm"):
            # A dance is danced standing, always, and arm in arm is walked
            # (bed-council B1.5: seated dancers sat motionless while
            # "Dancing"; a seated leader was never stood up).
            walkers = [] if (verb == "hug" and one_place) else [a_id, b_id]
        elif seated[a_id] and seated[b_id]:
            # ONE SIT/STAND LAW (bed-council B1.5). Both down on ONE bench or
            # bed: they stay (idle_engine.born_shape seats them beside, or
            # lays them in each other's arms) - and so do two lying on the
            # bare floor together. On two furnishings (two chairs across the
            # room, two beds) nobody can reach: both rise and meet standing.
            floor_pair = (not bases[0] and not bases[1]
                          and lying[a_id] and lying[b_id])
            walkers = [] if (one_place or floor_pair) else [a_id, b_id]
        elif verb in ("kiss", "embrace") and seated[a_id] != seated[b_id]:
            # One down (lying abed: B2.8, or seated), one standing: taken so,
            # the stander kissed air a metre above her while she lay or sat
            # on, unturned. DEPENDS WHO STARTS IT (user 12-02; `a_id` is the
            # offerer): the STANDER reaching for her comes DOWN to her
            # (_stander_comes_down); the one down reaching UP rises to meet
            # him, and both stand. (Hands held keep the old law: the stander
            # comes to her; a dance and an arm stand both, above.)
            if not seated[a_id]:
                came = _stander_comes_down(conn, verb, a_id, b_id, recs[b_id],
                                           lying[b_id], now_min, locations)
                if came is not None:
                    return came
            walkers = [a_id, b_id]
            # The client stands the one who rises (bind_gate's `moved`
            # shape): she sat or lay on while the server stood her.
            rose = [{"cid": c, "pose": _floor_pose("stand")}
                    for c in walkers if seated[c]]
        else:
            walkers = [a_id] if not seated[a_id] else [b_id]
        # A body the hold keeps on her KNEES (idle_engine._kneel_shape: she
        # was kneeling when it began) walks nowhere and is not stood up.
        try:
            from db import idle_engine as _ie_kw
            walkers = [c for c in walkers
                       if (_ie_kw._held_poses.get(c) or {}).get("kneel_began") != c]
        except Exception:
            pass
        for c in walkers:
            room = (locations or {}).get(c)
            r = recs[c]
            if room and (r.get("station") or not r
                         or r.get("verb") != "stand"):
                pose_book.hold_floor(conn, c, room, "stand", now_min,
                                     src="bracket")
                # the seat / stance she took in the talk is stale now
                pose_book.drop_parley_pose(c)
        return [m for m in rose if m["cid"] in walkers]
    except Exception as exc:
        print(f"[handshake] walker floor hold skipped: {exc}")
    return []


def _floor_pose(verb):
    """A floor body in an act result's `pose` shape (bind_gate `moved`)."""
    from db import posture
    return {"asset_id": None, "asset_name": "", "verb": verb,
            "station_id": None, "slot": None,
            "kind": posture.ACT_STANCES.get(verb) or "stand"}


def _stander_comes_down(conn, verb, a_id, b_id, rec_b, b_lying, now_min,
                        locations):
    """THE STANDER STARTS IT (user 12-02, "depends who starts it"): `a_id`,
    on his feet, reached for `b_id`, who sits or lies on a furnishing. He
    comes down to her: the place BESIDE her on her bench or bed (she, lying,
    sits up to the edge on her own half), and the hold is born seated beside
    (idle_engine.born_shape: seat_kiss / seat_embrace). No place beside her
    (a single chair, a full bench): he kneels at her feet where
    bind_rules gives the hold a kneel shape (kneel_before_seated, an
    intimate hold), else None and she rises (the caller). On the bare floor
    there is no seat beside her: None. -> the `moved` list, or None."""
    from db import pose_book, bind_gate, bind_rules
    from db import idle_engine as _ie
    room = (locations or {}).get(b_id)
    base, b_slot = pose_book.split_slot(rec_b.get("station"))
    if not base or not room or (locations or {}).get(a_id) != room:
        return None
    assets = []
    try:
        import act_engine
        assets = act_engine.affordances_for(conn, room)["assets"]
    except Exception as exc:
        print(f"[handshake] come-down assets skipped: {exc}")
    asset = next((x for x in assets if x.get("id") == base),
                 {"id": base, "name": rec_b.get("name")})
    slot = bind_gate._free_slot_beside(conn, asset, b_id, a_id, now_min)
    nature = (_ie.pose_of(a_id) or {}).get("nature") or "tender"
    # The PAIR_POSES row only (it carries `by`): a tender kiss's own kneel
    # row ("kneeling", both down) is no shape for one kneeling at a seat.
    _kr = bind_rules.rule(verb, "kneel", nature=nature, partner_posture="seat")
    kneel = _kr.get("variant") if _kr.get("by") else None
    if kneel and not bind_rules.allowed(kneel, nature):
        kneel = None
    if slot is False and not kneel:
        return None
    moved = []

    def _sit(cid, at):
        c = pose_book.claim(conn, cid, room, asset, "sit", now_min, slot=at,
                            src="bracket", assets=assets)
        if c.get("ok"):
            pose_book.drop_parley_pose(cid)
            moved.append({"cid": cid, "pose": {
                "asset_id": base, "asset_name": asset.get("name") or "",
                "verb": "sit", "station_id": c.get("station"),
                "slot": c.get("slot"), "kind": "seat"}})
        return c.get("ok")

    # She sits up on her own place first (a bed's edge is its seat).
    if b_lying and not _sit(b_id, b_slot):
        return None
    if slot is not False and _sit(a_id, slot):
        _ie.born_shape(conn, [a_id, b_id], now_min, a_id)
        return moved
    if not kneel:
        return None   # the place beside was lost: the caller stands both
    pose_book.hold_floor(conn, a_id, room, "kneel", now_min, src="bracket")
    pose_book.drop_parley_pose(a_id)
    _ie.set_pose_variant(a_id, kneel, by=a_id, moved=a_id)
    moved.append({"cid": a_id, "pose": _floor_pose("kneel")})
    return moved


def settle(conn, verb, offerer, answerer, accept, now_min, *, locations,
           player_id=None, sess=None, rolled=None, by="reply",
           tag="handshake", begun=None, intimacy_mode=None, place=None,
           gift=None, stake=None):
    """An offered deed, answered. `offerer` / `answerer` are character dicts
    (id, name, roles). Mutates the world on accept; never raises.

    -> {"verb", "accepted" (the answer), "done" (the deed happened),
        "line" (the third-person line, asterisks and all), "who" (whose deed
        or refusal the line is), "style" ("done"|"declined"),
        "pose_engaged" (wire block or None), "act" (the mover's perform_act
        result, bed verbs only), "conceived" (mother's cid or None)}

    `intimacy_mode` ('fade' | 'play') decides the child deed's gate
    (lie_together_open); None reads the live setting. `stake` = the
    arm-wrestle reach ({amount} in pence, 0 = for pride); an arm_wrestle's
    result also carries `bout` {winner, loser, wager, margin} when it was held."""
    ce = _ce()
    verb = ce.canonical_what(verb)
    if begun is None and sess is not None:
        begun = getattr(sess, "intimacy_begun", None)
    a_id, b_id = offerer.get("id"), answerer.get("id")
    a_nm = offerer.get("name") or "Someone"
    b_nm = answerer.get("name") or "someone"
    out = {"verb": verb, "accepted": bool(accept), "done": False,
           "line": None, "who": b_id, "style": "declined",
           "pose_engaged": None, "act": None, "conceived": None,
           "barred": False}
    # THE MINOR FENCE (2026-10-04) — the backstop under every door: ONE settle
    # serves every direction, so no romantic deed with a minor (or a soul of
    # unknown age) party can land through it whatever offered it or whoever
    # answered. A hold_hands is friendly then and passes. The deed menu's
    # grammar, the player's offer token and parley_turn's second fence refuse
    # earlier; this one is reached only when they were bypassed. The line is a
    # UI verdict (contact_engine.BARRED_LINE), never a spoken one.
    if ce.romance_refused(conn, verb, a_id, b_id):
        out.update(line=ce.BARRED_LINE, who=a_id, barred=True)
        print(f"[{tag}] {verb} refused: a minor (or an unknown age) is "
              f"party to it")
        # The offerer's ATTEMPT on a child of 12 or under is a crime (Crimes
        # & Punishment C4); 13-15 records nothing. Never raises.
        try:
            from db import crime_actions as _ca_cw
            _ca_cw.record_child_wrong(conn, a_id, b_id, now_min,
                                      locations=locations)
        except Exception as _cwx:
            print(f"[{tag}] child-wrong deed skipped: {_cwx}")
        return out
    if verb == "walk":
        # WALK TOGETHER (plans/walk-together.md P2): a proposal to walk to a
        # PLACE, made inside a walking hold. Not a deed of two bodies (it is
        # in no *_WHATS list); `place` = {"place_id", "place_name"}.
        return _settle_walk(conn, out, offerer, answerer, accept, now_min,
                            locations=locations, player_id=player_id,
                            place=place, tag=tag)
    if verb in GIFT_VERBS:
        # THE GIFT (2026-10-25): coin or a carried thing, offered by hand;
        # `gift` = the reach ({amount} | {item_id, item_name}).
        return _settle_gift(conn, out, offerer, answerer, accept, now_min,
                            locations=locations, gift=gift, tag=tag)
    if verb == "arm_wrestle":
        # THE ARM-WRESTLE (2026-11-02): an offer of a bout, no bodies joined
        # (no pose, no minor fence - fight_law.arm_wrestle_barred guards it).
        return _settle_arm_wrestle(conn, out, offerer, answerer, accept,
                                   now_min, locations=locations, stake=stake,
                                   tag=tag)
    if verb == "loan":
        # THE LOAN IN PERSON (Living Towns): a sum asked of a lender, settled on his own answer
        # (`stake` carries the reach: {amount} in pence).
        return _settle_loan(conn, out, offerer, answerer, accept, now_min,
                            locations=locations, loan=stake, tag=tag)
    if verb == "demand_key":
        # A KEY DEMANDED BACK (inn-arrival W2c, db/key_deeds.py): the holder's own answer.
        # `stake` carries the reach ({key_id, key_label}). Accept: the key is looked at AGAIN and
        # moves to the lord; a refusal is a `slight`. No pose, no bodies.
        return _settle_demand_key(conn, out, offerer, answerer, accept, now_min,
                                  locations=locations, reach=stake, tag=tag)
    if verb == "ask_way":
        # THE WAY ASKED, NOT TAKEN (Q2, 2026-11-14): a question of a soul, no bodies, no deed
        # minted, never a romantic sight. `stake` carries the reach (way_sid, way_lot,
        # way_resident). The place is learned ONLY on his own accepting answer.
        return _settle_ask_way(conn, out, offerer, answerer, accept, locations=locations,
                               reach=stake, tag=tag)
    if not accept:
        # bf1107 B-SCENE-3: a declined intimacy deed is remembered on the
        # session, so a proposition scene's end-of-budget consent step never
        # asks a pair that already said no (npc_scene._budget_consent).
        if verb in ce.NEEDS_INTIMACY or verb in ce.INTIMATE_VERBS:
            try:
                _dec = getattr(sess, "intimacy_declined", None)
                if _dec is None and sess is not None:
                    _dec = set()
                    sess.intimacy_declined = _dec
                if _dec is not None:
                    _dec.add("|".join(sorted((a_id, b_id))))
            except Exception:
                pass
        # Predators & Shadows: asking a mortal directly to drink their blood
        # is never risk-free — a declined ask_drink exposes the vampire secret
        # to the mortal they asked.
        if verb == "ask_drink" and feeding_open(conn, "ask_drink", offerer, answerer):
            try:
                from db import crime_actions as _ca_ad
                if _ca_ad._expose_vampire(conn, a_id, b_id, int(now_min), via="told"):
                    out["vampire_exposed"] = True
            except Exception as exc:
                print(f"[{tag}] ask_drink decline exposure skipped: {exc}")
        out["line"] = ce.deed_line(verb, a_nm, b_nm, "declined")
        print(f"[{tag}] {b_nm} declines the {verb} from {a_nm}")
        return out
    # CONSENSUAL FEEDING (vampires R6): settled by the ONE bite resolution,
    # here, BEFORE any pose could begin — no hold, no bed, no love bar.
    if verb in ce.FEEDING_VERBS:
        return _settle_feeding(conn, out, offerer, answerer, now_min,
                               locations=locations, tag=tag)
    # THE LORD'S TWO HANDS (chip audit 2026-10-12): a lord walks with at most
    # two souls (arm or hand). main.py's chip checks the cap for a hold_hands
    # only; this is the backstop under every door, so a TAKEN arm (or a hand
    # an NPC offers) cannot make a third walking partner.
    if verb in ("arm", "hold_hands") and player_id \
            and player_id in (a_id, b_id):
        try:
            from db import idle_engine as _ie_cap
            _other = b_id if a_id == player_id else a_id
            _wp = _ie_cap.walking_hold_partners(player_id)
            if _other not in _wp and len(_wp) >= 2:
                if a_id == player_id:
                    out["line"] = ce.self_full_line(verb, a_nm, b_nm)
                else:
                    out["line"] = ce.third_refusal(verb, a_nm, b_nm, "")
                out["who"] = a_id
                print(f"[{tag}] {verb} refused: the lord already walks with "
                      f"two ({len(_wp)})")
                return out
        except Exception as _capx:
            print(f"[{tag}] walking-cap backstop skipped: {_capx}")
    # Which line names whom: the generic one is {offerer} {answerer}; a bed
    # plan swaps it to {mover} {anchor} (chip audit item 13).
    _line_a, _line_b, _line_who = a_nm, b_nm, a_id
    try:
        from db import idle_engine as _ie
        bodies = {a_id: offerer, b_id: answerer}
        bed = bed2 = None
        if verb in ce.NEEDS_INTIMACY:
            return _settle_lie_together(conn, out, offerer, answerer,
                                        now_min, locations=locations,
                                        player_id=player_id, sess=sess,
                                        rolled=rolled, by=by, tag=tag,
                                        mode=intimacy_mode, begun=begun)
        if verb in ce.INTIMATE_VERBS:
            return _settle_intimacy(conn, out, offerer, answerer, now_min,
                                    locations=locations, by=by, tag=tag,
                                    begun=begun, player_id=player_id, sess=sess)
        if verb in ce.BED_VERBS:
            # bf1107 lie_beside_floor_reoffered (user 11-07): a pair already
            # lying on the floor of one room together has nothing to do - a
            # repeat re-runs no floor settle and prints no second "lies down"
            # line (quiet, like the already-intimate backstop; callers file
            # no blank deed for an empty line).
            if verb == "lie_beside":
                _fa = _lies_on_floor(conn, a_id, now_min)
                _fb = _lies_on_floor(conn, b_id, now_min)
                if _fa and _fb and _fa[0] == _fb[0]:
                    out.update(done=False, who=a_id, line="", style="declined")
                    print(f"[{tag}] lie_beside ignored: already lying on the "
                          f"floor together")
                    return out
            plan = bed_plan(conn, b_id, a_id, now_min, locations)
            if not plan.get("ok"):
                _an = bodies.get(plan.get("anchor"), answerer)
                # chip audit 2026-10-12: a full bed and no bed at all are
                # different refusals (the line said "neither is lying down"
                # over a bed with no place free).
                out["line"] = ce.deed_line(
                    verb, a_nm, _an.get("name") or b_nm,
                    "full" if plan.get("why") == "full" else "no_bed")
                out["who"] = a_id
                print(f"[{tag}] {verb} refused by the room: {plan.get('why')}")
                return out
            _mv = bodies.get(plan["mover"]) or {}
            _an2 = bodies.get(plan["anchor"]) or {}
            res = _to_the_bed(conn, plan, bodies, sess=sess)
            # B-SCENE-1: a pair taking a free bed from standing places BOTH
            # bodies (bed_plan's `also`).
            res2 = None
            if res.get("ok") and plan.get("also"):
                res2 = _to_the_bed(
                    conn, dict(plan, mover=plan["also"]["mover"],
                               slot=plan["also"]["slot"]), bodies, sess=sess)
                if not res2.get("ok"):
                    res = res2
            out["act"] = res
            if not res.get("ok"):
                out["line"] = ce.deed_line(
                    verb, _mv.get("name") or a_nm, _an2.get("name") or b_nm,
                    "no_place")
                out["who"] = a_id
                print(f"[{tag}] {verb}: the place would not take them "
                      f"({res.get('narration')})")
                return out
            # bed_plan tries the ANSWERER's bed first: when the offerer is
            # the one abed, the ANSWERER is the mover. The accepted line
            # names the mover, then the soul she lies beside.
            _line_a = _mv.get("name") or a_nm
            _line_b = _an2.get("name") or b_nm
            _line_who = plan["mover"]
            bed = {"cid": plan["mover"],
                   "station_id": ((res.get("pose") or {}).get("station_id")
                                  or (None if plan.get("floor") else
                                      f"{plan['asset']['id']}:{plan['slot']}")),
                   "asset_id": (plan["asset"] or {}).get("id"),
                   "slot": plan["slot"],
                   "verb": "lie"}
            if plan.get("floor"):
                bed["ground"] = plan["floor"]
            # bf1107 FX1 (Argon B-SCENE-1): the `also` mover is staged on the
            # client too (pose_engaged.beds), or she is left standing.
            bed2 = None
            if res2 and res2.get("ok") and plan.get("also"):
                bed2 = {"cid": plan["also"]["mover"],
                        "station_id": ((res2.get("pose") or {}).get("station_id")
                                       or (None if plan.get("floor") else
                                           f"{plan['asset']['id']}:{plan['also']['slot']}")),
                        "asset_id": (plan["asset"] or {}).get("id"),
                        "slot": plan["also"]["slot"],
                        "verb": "lie"}
                if plan.get("floor"):
                    bed2["ground"] = plan["floor"]
        _kept_lap = False   # a kiss / embrace taken on the lap she sits on
        if verb == "arm":
            # The non-player walks at the player's side - the abreast tail.
            # NPC<->NPC (walk-together P1, law 6): neither is the lord, so the
            # ANSWERER follows the OFFERER, abreast - whoever offered the hold
            # leads the pair (the leader's feet carry her, idle_engine
            # _advance_gotos). Lord pairs are unchanged: the NPC follows him.
            _pl_in = bool(player_id) and player_id in (a_id, b_id)
            if _pl_in:
                follower = a_id if a_id != player_id else b_id
                leader = b_id if follower == a_id else a_id
            else:
                follower, leader = b_id, a_id
            if (player_id and leader == player_id) or not _pl_in:
                if _pl_in:
                    try:
                        from db import order_engine as _oe
                        _oe.clear_self(conn, follower)
                    except Exception:
                        pass
                # A new hold between the pair ends the other store's hold
                # between them (an embrace begun over an arm walk left both
                # alive): end any pose of the pair, and an arm note running
                # the OTHER way; this arm's own note is re-begun below.
                _ie.end_holds_between(conn, a_id, b_id, now_min,
                                      skip_follower=follower)
                _fort = _ie.fort_of_room(conn, (locations or {}).get(follower))
                _f = bodies.get(follower) or {}
                _l = bodies.get(leader) or {}
                if _pl_in:
                    _res = _ie._begin_follow(
                        conn, _fort, follower, _f.get("name") or "someone",
                        {"is_player": True, "cid": leader,
                         "name": _l.get("name")},
                        locations, [], leader, None, now_min,
                        reason="arm in arm", max_min=240, on_lost="seek",
                        abreast=True)
                else:
                    # reason "hold": _advance_follows' parley check lets a
                    # hold's note stand through a talk (an NPC<->NPC note is
                    # otherwise ended the moment either is in a parley);
                    # on_lost "end": a lost partner lets go, she does not
                    # hunt. max_min is moot - a walking hold has no timer.
                    _res = _ie._begin_follow(
                        conn, _fort, follower, _f.get("name") or "someone",
                        {"is_player": False, "cid": leader,
                         "name": _l.get("name")},
                        locations, [], player_id, None, now_min,
                        reason="hold", max_min=240, on_lost="end",
                        abreast=True)
                if _res != "follow:begin":
                    # chip audit 2026-10-12: the arm was marked done (and the
                    # accepted line told) even when the follow never began
                    # (away, unseen, an infant) - no hold, no arm taken.
                    out["line"] = ce.deed_line(verb, a_nm, b_nm, "failed")
                    out["who"] = b_id
                    print(f"[{tag}] arm not begun ({_res})")
                    return out
                if _res == "follow:begin":
                    out["pose_engaged"] = {"verb": "arm",
                                           "partners": [leader, follower],
                                           "by": by, "lasting": True}
                    # An arm is a hold beginning (idle_engine.begin_pose
                    # refuses `arm`, so its door is here): neither body keeps
                    # a placement, one owner steers the walk.
                    _ie._drop_hold_placements(conn, [leader, follower],
                                              "arm begins")
                    # Both on their feet, the leader too (B1.5).
                    _walkers_off_furniture(conn, "arm", leader, follower,
                                           now_min, locations, player_id)
        elif verb in ce.ONE_TURN_VERBS:
            # Plays and releases itself: no held bind outlives the turn.
            # A HUG IS TAKEN STANDING (bug inbox 10-29): both seats are given
            # up unless the pair already share one bench or bed (the client
            # stands them in the same breath, InteriorTier onPoseEngaged).
            if verb == "hug":
                try:
                    from db import pose_book as _pb_hug
                    _st = [((_pb_hug.get(conn, c, now_min) or {}).get("station") or "")
                           for c in (a_id, b_id)]
                    _bases = [_pb_hug.split_slot(x)[0] if x else "" for x in _st]
                    if not (_bases[0] and _bases[0] == _bases[1]):
                        _ie._drop_hold_placements(conn, [a_id, b_id], "a hug is taken standing")
                except Exception as _hx:
                    print(f"[{tag}] hug stand-up skipped: {_hx}")
            out["pose_engaged"] = {"verb": verb, "partners": [a_id, b_id],
                                   "by": by, "lasting": False}
        else:
            # A new hold between the SAME pair keeps its intimacy: intimacy
            # is a layer on whatever they hold, and only a station, a walk,
            # a blow, leaving or letting go ends it.
            _was = shared_bind(a_id, b_id)
            from db import bind_rules as _br_hs
            _laps = {c: (_ie.pose_of(c) or {}).get("on") for c in (a_id, b_id)
                     if _was and (_ie.pose_of(c) or {}).get("on")}
            # An arm walk between the pair is a hold of the OTHER store:
            # a new pose replaces it (read AFTER _was, which sees it).
            _ie.end_holds_between(conn, a_id, b_id, now_min, poses=False)
            # who-moves audit 2026-10-12: the offerer is recorded, so the
            # client knows who walks to whom.
            _ie.begin_pose(conn, verb, [a_id, b_id], now_min, locations,
                           by_cid=a_id)
            _kept = (_was or {}).get("nature") or "tender"
            if _kept != "tender":
                _ie.set_pose_nature(a_id, _kept)
            # SHE IS ON HIS LAP ALREADY (user 12-02, the player's eye): a kiss
            # or an embrace between the pair keeps the lap (or astride) it is
            # taken on - nobody comes down beside, kneels or rises.
            _wv = (_was or {}).get("variant")
            if verb in ("kiss", "embrace") and _laps and (
                    _wv in _br_hs.LAP_VARIANTS or _wv == "astride"):
                _ie.set_pose_variant(a_id, _wv, by=_was.get("variant_by"),
                                     on=_laps, moved=a_id)
                _kept_lap = True
            out["pose_engaged"] = {"verb": verb, "partners": [a_id, b_id],
                                   "by": by, "lasting": True,
                                   "nature": _kept,
                                   "intimate": _kept != "tender",
                                   "approach_by": a_id}
            if _kept_lap:
                out["pose_engaged"]["on"] = dict(_laps)
            # bf1107 A-POSE-1: an embrace begun while one stood BEHIND the
            # other starts as from_behind (idle_engine.begin_pose reads the
            # placement); the wire carries the shape so the client draws it.
            try:
                _pv = _ie.pose_of(a_id) or {}
                if _pv.get("variant"):
                    out["pose_engaged"].update(
                        variant=_pv.get("variant"),
                        variant_by=_pv.get("variant_by"),
                        moved_by=_pv.get("moved_by"))
            except Exception as _pvx:
                print(f"[{tag}] pose variant read skipped: {_pvx}")
        if out["pose_engaged"] is not None and not bed \
                and verb in _STANDING_HOLDS and not _kept_lap:
            _mv = _walkers_off_furniture(conn, verb, a_id, b_id, now_min,
                                         locations, player_id)
            if _mv:
                # Who came down beside her, knelt, or rose (user 12-02): the
                # client stages each (bind_gate's `moved`), and the shape the
                # hold took in the same breath rides the wire.
                _pv = _ie.pose_of(a_id) or {}
                out["pose_engaged"].update(
                    moved=_mv, variant=_pv.get("variant"),
                    variant_by=_pv.get("variant_by"),
                    moved_by=_pv.get("moved_by"))
        if out["pose_engaged"] is not None and bed:
            out["pose_engaged"]["bed"] = bed
            if bed2:
                out["pose_engaged"]["beds"] = [bed, bed2]
        # In the request's ordered churn (db/pose_churn), where it happened.
        from db import pose_churn as _pc_hs
        _pc_hs.note("engaged", out["pose_engaged"])
        # The love bar on an accepted tenderness (bound pairs only —
        # tender_fill asks the graph itself).
        if verb in ce.TENDER_LOVE:
            ce.tender_fill(conn, a_id, b_id, verb, now_min)
        # Only a lover's KISS is a deed (user, 2026-10-21: an embrace raises
        # eyebrows, no more - the kiss is the line; the embrace still feeds
        # the love bar above). A hug, a dance, an arm or held hands is no
        # deed: a parent's hug of a child must never read as a crime against
        # one.
        if verb == "kiss":
            try:
                from db import deeds
                deeds.record_intimacy(conn, a_id, b_id,
                                      place_id=(locations or {}).get(a_id) or "",
                                      minute=now_min, kind="tenderness")
            except Exception as exc:
                print(f"[deeds] tenderness deed skipped: {exc}")
        out.update(done=True, who=_line_who, style="done",
                   line=ce.deed_line(verb, _line_a, _line_b, "accepted"))
        print(f"[{tag}] {b_nm} takes the {verb} from {a_nm}")
        # bf1107 U4 (user 11-07: nobody reacts to public displays): the room's bystanders react
        from db import pda_reaction as _pda; _pda.react(conn, a_id, b_id, verb, now_min, locations=locations, player_id=player_id)
    except Exception as exc:
        print(f"[{tag}] settle failed: {exc}")
        # chip audit 2026-10-12: only an ACCEPTED deed reaches here (a no
        # returned above), so a broken settle is "willing, nothing comes of
        # it" - never the "declined" of a soul who said yes.
        if out["line"] is None:
            out["line"] = ce.deed_line(verb, a_nm, b_nm, "failed")
    return out


def _settle_walk(conn, out, offerer, answerer, accept, now_min, *, locations,
                 player_id, place, tag):
    """The walk offer, answered (plans/walk-together.md, law 2). Nobody has
    moved yet. DECLINE (or a hold that is gone, or no place): nothing moves,
    the hold is KEPT, the line is a fixed narration. ACCEPT: with the lord in
    the pair the server moves no one - the answer carries `walk_together`
    ({place_id, place_name, with:[npc cid]}) and the CLIENT walks the lord
    with the partner locked at his side; between two NPCs the PROPOSER's goto
    (purpose walk_together) starts and the partner is carried by the leader's
    step (idle_engine.begin_walk_together)."""
    ce = _ce()
    from db import idle_engine as _ie
    a_id, b_id = offerer.get("id"), answerer.get("id")
    a_nm = offerer.get("name") or "Someone"
    b_nm = answerer.get("name") or "someone"
    pid = (place or {}).get("place_id")
    pnm = (place or {}).get("place_name") or "there"
    out["who"] = b_id
    held = b_id in _ie.walking_hold_partners(a_id)
    ok = bool(accept) and held and bool(pid)
    _no_way = False
    if accept and not ok:
        print(f"[{tag}] walk to {pnm} not taken up: "
              + ("no hold stands between them" if not held else "no place"))
    if ok and player_id and player_id in (a_id, b_id):
        # Server-side record of the lord's walk so no menu or offer repeats
        # its destination mid-walk (bug 20261120-223806).
        _ie.set_player_walk(player_id, pid, b_id if a_id == player_id else a_id)
        out["walk_together"] = {
            "place_id": pid, "place_name": pnm,
            "with": [b_id if a_id == player_id else a_id]}
    elif ok:
        res = _ie.begin_walk_together(
            conn, a_id, a_nm, b_id, b_nm, pid, pnm, locations, now_min,
            player_id=player_id)
        if res != "goto:begin":
            print(f"[{tag}] walk to {pnm} could not begin: {res}")
            ok = False
            # The hold stands, the goto was refused: the way would not open
            # (chip audit 2026-10-12: it read as "no longer walk together").
            _no_way = res != "nohold"
    if ok:
        out.update(done=True, who=a_id, style="done",
                   line=ce.deed_line("walk", a_nm, b_nm, "accepted", pnm))
        print(f"[{tag}] {b_nm} takes up the walk to {pnm} from {a_nm}")
    elif accept:
        out["line"] = ce.deed_line("walk", a_nm, b_nm,
                                   "no_way" if _no_way else "lapsed", pnm)
        print(f"[{tag}] {b_nm} would take the walk to {pnm} from {a_nm}, "
              f"but it cannot be walked")
    else:
        out["line"] = ce.deed_line("walk", a_nm, b_nm, "declined", pnm)
        print(f"[{tag}] {b_nm} declines the walk to {pnm} from {a_nm}")
    return out


# ---------------------------------------------------------------------------
# THE GIFT - coin or a carried thing, offered by hand and settled on the answer
# ---------------------------------------------------------------------------

# The two offer kinds that are gifts. Not handshake whats (contact_engine
# HANDSHAKE_WHATS): no bodies are joined, so no pose, no minor fence.
GIFT_VERBS = ("give", "give_item")


def _the(name):
    n = str(name or "").strip() or "something"
    return n if n.lower().startswith(("the ", "a ", "an ")) else f"the {n}"


def gift_line(kind, a_nm, b_nm, *, verb="give", amount=0, item_name=""):
    """The third-person line a gift leaves (UI and the shared record, narration
    - never a spoken line). kind: offered | accepted | declined | no_coin |
    no_item. `amount` is pence."""
    from db import finance_model as _fm
    a, b = a_nm or "Someone", b_nm or "someone"
    what = (_fm.fmt_lsd(int(amount or 0)) if verb == "give"
            else _the(item_name).lower())
    if kind == "offered":
        return f"*{a} holds out {what} to {b}.*"
    if kind == "accepted":
        return f"*{a} gives {b} {what}.*"
    if kind == "declined":
        return (f"*{b} will not take {a}'s coin.*" if verb == "give"
                else f"*{b} will not take {what} from {a}.*")
    if kind == "no_coin":
        return f"*{a} would give {b} {what}, but the purse holds less.*"
    return f"*{a} would give {b} {what}, but it is no longer to hand.*"


def _settle_gift(conn, out, offerer, answerer, accept, now_min, *, locations,
                 gift, tag):
    """The gift, answered. Nothing has moved yet. DECLINE: nothing moves, the
    line is the refusal (the answerer's). ACCEPT: the purse (or the satchel) is
    looked at AGAIN - the lord may have spent or lost it since he reached - and
    the coin moves through dialogue_actions._give_gold (the ONE coin door; it
    records the gift deed and the receiver learns it), a thing through
    dialogue_actions._give_item (the same deed, the item's name); a gift he can
    no longer make fails with a line of its own and moves nothing."""
    import dialogue_actions as _dax
    from db import purse as _purse
    a_id, b_id = offerer.get("id"), answerer.get("id")
    a_nm = offerer.get("name") or "Someone"
    b_nm = answerer.get("name") or "someone"
    verb = out["verb"]
    gift = gift or {}
    try:
        amount = max(0, int(gift.get("amount") or 0))
    except (TypeError, ValueError):
        amount = 0
    item_id = str(gift.get("item_id") or "")
    item_name = str(gift.get("item_name") or "")
    out["who"] = b_id
    kw = dict(verb=verb, amount=amount, item_name=item_name)
    if not accept:
        out["line"] = gift_line("declined", a_nm, b_nm, **kw)
        print(f"[{tag}] {b_nm} declines the {verb} from {a_nm}")
        return out
    ok = False
    try:
        if verb == "give":
            if amount > 0 and _purse.balance(conn, ("char", a_id)) >= amount:
                ok = _dax._give_gold(conn, a_id, b_id, amount) == amount
            why = "no_coin"
        else:
            res = _dax._give_item(conn, a_id, b_id, item_id)
            ok = bool(res.get("ok"))
            if ok:
                kw["item_name"] = res.get("name") or item_name
            why = "no_item"
    except Exception as exc:
        print(f"[{tag}] {verb} from {a_nm} to {b_nm} failed: {exc}")
        ok, why = False, "no_coin" if verb == "give" else "no_item"
    if ok:
        out.update(done=True, who=a_id, style="done",
                   line=gift_line("accepted", a_nm, b_nm, **kw))
        print(f"[{tag}] {b_nm} takes the {verb} from {a_nm}")
    else:
        out["who"] = a_id
        out["line"] = gift_line(why, a_nm, b_nm, **kw)
        print(f"[{tag}] {b_nm} would take the {verb} from {a_nm}, but it "
              f"can no longer be made")
    return out


# ---------------------------------------------------------------------------
# THE ARM-WRESTLE - a bout offered, for a stake or for pride, settled on the answer
# ---------------------------------------------------------------------------

def arm_wrestle_line(kind, a_nm, b_nm, *, winner_nm="", loser_nm="",
                     wager=0, stake=None):
    """The third-person line an arm-wrestle leaves (UI and the shared record,
    narration - never a spoken line). kind: offered | declined | no_purse |
    barred | bout. `wager` is pence; 0 = for pride (no coin moved)."""
    from db import finance_model as _fm
    a, b = a_nm or "Someone", b_nm or "someone"
    if kind == "offered":
        if stake is not None:     # the stake in pence; 0 = for pride
            if int(stake or 0) > 0:
                return (f"*{a} challenges {b} to arm-wrestle for a stake of "
                        f"{_fm.fmt_lsd(int(stake))}.*")
            return f"*{a} challenges {b} to arm-wrestle, for pride alone.*"
        return f"*{a} challenges {b} to arm-wrestle.*"
    if kind == "declined":
        return f"*{b} will not arm-wrestle {a}.*"
    if kind == "no_purse":
        return (f"*{a} and {b} would arm-wrestle, but a purse cannot "
                "cover the stake.*")
    if kind == "barred":
        return f"*{a} and {b} cannot arm-wrestle now.*"
    w, l = winner_nm or a, loser_nm or b
    if int(wager or 0) > 0:
        return (f"*{a} and {b} set their elbows and wrestle: {w} beats {l} "
                f"and takes the stake of {_fm.fmt_lsd(int(wager))}.*")
    return (f"*{a} and {b} set their elbows and wrestle: {w} beats {l}, "
            "for pride alone - no coin changes hands.*")


def _settle_arm_wrestle(conn, out, offerer, answerer, accept, now_min, *,
                        locations, stake, tag):
    """The arm-wrestle, answered. Nothing has moved yet. DECLINE: nothing
    moves, the line is the refusal (the answerer's). ACCEPT: fight_law's bout
    is held (it looks at both purses and at the body again - the lord may have
    spent his coin, or she may have lain down, since he reached); a bout that
    cannot be held fails with a plain line of its own and NOTHING moves - a
    stake never silently becomes a bout for nothing. On a held bout the result
    carries `bout` and the line names winner, loser and the stake."""
    from db import fight_law as _fl
    a_id, b_id = offerer.get("id"), answerer.get("id")
    a_nm = offerer.get("name") or "Someone"
    b_nm = answerer.get("name") or "someone"
    out["who"] = b_id
    if not accept:
        out["line"] = arm_wrestle_line("declined", a_nm, b_nm)
        print(f"[{tag}] {b_nm} declines the arm_wrestle from {a_nm}")
        _fl.record_arm_wrestle_attempt(a_id, b_id, now_min)   # the moment has passed
        return out
    try:
        amount = max(0, int((stake or {}).get("amount") or 0))
    except (TypeError, ValueError):
        amount = 0
    try:
        res = _fl.arm_wrestle(conn, a_id, b_id, amount, now_min,
                              locations=locations)
    except Exception as exc:
        print(f"[{tag}] arm_wrestle {a_nm} v {b_nm} failed: {exc}")
        res = {"ok": False, "reason": "error"}
    if not res.get("ok"):
        out["who"] = a_id
        out["line"] = arm_wrestle_line(
            "no_purse" if res.get("reason") == "insufficient funds"
            else "barred", a_nm, b_nm)
        print(f"[{tag}] {b_nm} would arm-wrestle {a_nm}, but it cannot be "
              f"held ({res.get('reason')})")
        return out
    _fl.record_arm_wrestle_attempt(a_id, b_id, now_min)
    names = {a_id: a_nm, b_id: b_nm}
    out.update(done=True, who=a_id, style="done",
               bout={"winner": res["winner"], "loser": res["loser"],
                     "wager": int(res["wager"]), "margin": int(res["margin"])},
               line=arm_wrestle_line(
                   "bout", a_nm, b_nm, winner_nm=names.get(res["winner"]),
                   loser_nm=names.get(res["loser"]), wager=res["wager"]))
    print(f"[{tag}] {b_nm} arm-wrestles {a_nm}: {out['line']}")
    return out


# ---------------------------------------------------------------------------
# THE LOAN IN PERSON (Living Towns, db/loan_in_person.py) - asked of a lender, settled on his answer
# ---------------------------------------------------------------------------

def loan_line(kind, a_nm, b_nm, *, amount=0, rate_pct=0.0):
    """The third-person line a loan asked in person leaves (UI and the shared record, narration -
    never a spoken line). kind: offered | declined | accepted | no_lend. `amount` is pence."""
    from db import finance_model as _fm
    a, b = a_nm or "Someone", b_nm or "someone"
    what = _fm.fmt_lsd(int(amount or 0))
    if kind == "offered":
        return f"*{a} asks {b} for a loan of {what}.*"
    if kind == "declined":
        return f"*{b} will not lend {a} the coin.*"
    if kind == "accepted":
        return (f"*{b} counts out {what} to {a}, at {float(rate_pct):g} in the hundred "
                "a month, and the debt is written.*")
    return f"*{b} would lend {a} {what}, but it can no longer be done.*"


def _settle_loan(conn, out, offerer, answerer, accept, now_min, *, locations, loan, tag):
    """The loan, answered. Nothing has moved yet. DECLINE: nothing moves, the line is the
    refusal (the lender's). ACCEPT: loan_in_person.lend looks at the lender's purse, the lord's
    credit and his seal AGAIN (a day of change may lie between the ask and a late answer) and strikes
    the same finance_loans loan; a loan that can no longer be made fails with a line of its own and
    NOTHING moves."""
    from db import loan_in_person as _lip
    a_id, b_id = offerer.get("id"), answerer.get("id")
    a_nm = offerer.get("name") or "Someone"
    b_nm = answerer.get("name") or "someone"
    out["who"] = b_id
    try:
        amount = max(0, int((loan or {}).get("amount") or 0))
    except (TypeError, ValueError):
        amount = 0
    if not accept:
        out["line"] = loan_line("declined", a_nm, b_nm, amount=amount)
        print(f"[{tag}] {b_nm} declines the loan asked by {a_nm}")
        return out
    try:
        res = _lip.lend(conn, a_id, b_id, amount)
    except Exception as exc:
        print(f"[{tag}] loan {a_nm} <- {b_nm} failed: {exc}")
        res = {"ok": False, "reason": "error"}
    if not res.get("ok"):
        out["who"] = a_id
        out["line"] = loan_line("no_lend", a_nm, b_nm, amount=amount)
        print(f"[{tag}] {b_nm} would lend {a_nm} {amount}d, but it cannot be done ({res.get('reason')})")
        return out
    out.update(done=True, who=a_id, style="done",
               line=loan_line("accepted", a_nm, b_nm, amount=amount, rate_pct=res["rate"] * 100.0))
    print(f"[{tag}] {b_nm} lends {a_nm} {amount}d at {res['rate'] * 100.0:g}%/month")
    return out


def ask_way_line(kind, a_nm, b_nm, what=""):
    """The third-person line the way asked leaves (UI narration, never a spoken line; it names
    only the KIND - the place's own name is not told here). kind: offered | declined | accepted |
    no_way. `what` is the trade asked after."""
    a, b = a_nm or "Someone", b_nm or "someone"
    w = str(what or "").strip().lower() or "a place"
    if kind == "offered":
        return f"*{a} asks {b} the way to the {w}.*"
    if kind == "declined":
        return f"*{b} gives {a} no direction.*"
    if kind == "accepted":
        return f"*{b} tells {a} the way.*"
    return f"*{b} cannot tell {a} the way.*"


def _settle_ask_way(conn, out, offerer, answerer, accept, *, locations, reach, tag):
    """The way asked, answered. Nothing has been learned yet. DECLINE: nothing is learned, the
    line is the refusal. ACCEPT: the lot the ask named is learned (known_places.learn_one,
    how='told') - but only when the answerer is a RESIDENT of the town (the grammar already locks
    a visitor to 'decline'; this is the backstop under it) and the ask carries a real lot. The
    answer carries `learned_place` {settlement_id, lot}, which parley_turn puts on the turn
    payload so the client's labels and directory update at once. Never a DeedNode."""
    a_id, b_id = offerer.get("id"), answerer.get("id")
    a_nm = offerer.get("name") or "Someone"
    b_nm = answerer.get("name") or "someone"
    r = reach or {}
    kind = r.get("way_kind") or ""
    out["who"] = b_id
    if not accept:
        out["line"] = ask_way_line("declined", a_nm, b_nm, kind)
        print(f"[{tag}] {b_nm} gives no direction to the {kind or 'place'} asked by {a_nm}")
        return out
    sid, lot = r.get("way_sid") or "", r.get("way_lot")
    if (not r.get("way_resident") or not sid or isinstance(lot, bool)
            or not isinstance(lot, int) or lot < 0):
        out["line"] = ask_way_line("no_way", a_nm, b_nm, kind)
        print(f"[{tag}] {b_nm} would tell {a_nm} the way to the {kind or 'place'}, "
              f"but it cannot be told (resident={r.get('way_resident')!r} sid={sid!r} lot={lot!r})")
        return out
    try:
        from db import known_places as _kp
        _kp.learn_one(conn, a_id, sid, lot, how="told")
    except Exception as exc:
        print(f"[{tag}] the way to lot {lot} in {sid} not learned: {exc}")
        out["line"] = ask_way_line("no_way", a_nm, b_nm, kind)
        return out
    out.update(done=True, who=b_id, style="done",
               line=ask_way_line("accepted", a_nm, b_nm, kind),
               learned_place={"settlement_id": sid, "lot": lot})
    print(f"[{tag}] {b_nm} tells {a_nm} the way to lot {lot} of {sid} ({kind})")
    return out


def _settle_demand_key(conn, out, offerer, answerer, accept, now_min, *, locations, reach, tag):
    """A key demanded back, answered (key_deeds.settle_demand). Nothing has moved yet."""
    from db import key_deeds as _kd
    a_id, b_id = offerer.get("id"), answerer.get("id")
    key_id = str((reach or {}).get("key_id") or "")
    try:
        place = (locations or {}).get(a_id) or ""
        res = _kd.settle_demand(conn, a_id, b_id, key_id, bool(accept), int(now_min),
                                lord_name=offerer.get("name") or "Someone",
                                holder_name=answerer.get("name") or "someone", place_id=place)
    except Exception as exc:
        print(f"[{tag}] key demand {a_id} <- {b_id} failed: {exc}")
        res = {"done": False, "line": None}
    out["who"] = b_id
    out["line"] = res.get("line")
    if res.get("done"):
        out.update(done=True, who=b_id, style="done")
    print(f"[{tag}] {answerer.get('name')} {'hands back' if res.get('done') else 'keeps'} "
          f"the key {key_id} asked by {offerer.get('name')}")
    return out


# ---------------------------------------------------------------------------
# CONSENSUAL FEEDING (vampires R6) — the one gate and the settle
# ---------------------------------------------------------------------------
# Who is a vampire is db/vampire.is_vampire (builder C's one reader) on the
# soul's hidden traits. Who KNOWS it is the disclosure ledger, read strictly
# (R11 — never familiarity.disclosed_items' fail-open): a KNOWS_FACT naming
# the Vampire, or the Vampire secret's own `known_to`. Every site asks
# feeding_open: the deed menu's offer enums (an NPC's grammar), parley_turn's
# NPC-offer pre-gate, and the settle below (the player's chip lands here).

# How much a willing feeding warms each toward the other (V4: "a small
# opinion gain"), through dialogue_actions._apply_stat's one edge writer.
FEEDING_OPINION = 3


def _hidden_traits_of(conn, who):
    """`who` a character dict carrying hidden_traits, or a cid (read)."""
    if isinstance(who, dict):
        if "hidden_traits" in who:
            return list(who.get("hidden_traits") or [])
        who = who.get("id")
    if not who or conn is None:
        return []
    try:
        res = conn.execute("MATCH (c:Character {id: $id}) "
                           "RETURN c.hidden_traits", {"id": who})
        if res.has_next():
            return list(res.get_next()[0] or [])
    except Exception as exc:
        print(f"[handshake] hidden traits skipped: {exc}")
    return []


def is_vampire_soul(conn, who):
    """True when `who` (a dict or a cid) is a vampire — db/vampire.is_vampire
    on their hidden traits. Fail-soft False."""
    try:
        from db import vampire as _vamp
        return bool(_vamp.is_vampire(_hidden_traits_of(conn, who)))
    except Exception as exc:
        print(f"[handshake] is_vampire skipped: {exc}")
        return False


def knows_vampire(conn, viewer, subject):
    """Does `viewer` KNOW that `subject` is a vampire? (Not whether it is
    true — callers ask is_vampire_soul for that.) Strict: a learned (never a
    claimed) KNOWS_FACT on the hidden trait or the secret whose quote names
    the Vampire, or the Vampire secret's `known_to` holding the viewer."""
    if not viewer or not subject:
        return False
    if viewer == subject:
        return True
    try:
        res = conn.execute(
            "MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->"
            "(b:Character {id: $b}) WHERE r.via <> 'claimed' "
            "AND r.key IN ['hidden_trait', 'secret'] RETURN r.claim",
            {"a": viewer, "b": subject})
        while res.has_next():
            if "vampire" in str(res.get_next()[0] or "").lower():
                return True
    except Exception as exc:
        print(f"[handshake] vampire knowledge read skipped: {exc}")
    try:
        from db import secret_store as _ss
        for e in _ss.read(conn, subject):
            if str(e.get("kind") or "").lower() == "vampire" \
                    and viewer in (e.get("known_to") or ()):
                return True
    except Exception as exc:
        print(f"[handshake] vampire secret read skipped: {exc}")
    try:
        res = conn.execute(
            "MATCH (v:Character {id: $v})-[k:KNOWS_DEED]->(d:Deed)"
            "<-[r:INVOLVED_IN]-(s:Character {id: $s}) "
            "WHERE d.kind = 'concealment' AND r.role = 'actor' "
            "AND coalesce(k.via, '') <> 'claimed' RETURN coalesce(d.ref_id, '')",
            {"v": viewer, "s": subject})
        while res.has_next():
            if str(res.get_next()[0] or "").strip().lower() == "vampire":
                return True
    except Exception as exc:
        print(f"[handshake] vampire deed read skipped: {exc}")
    try:
        import json as _json_sire
        res = conn.execute(
            "MATCH (s:Character {id: $s}) RETURN s.physique",
            {"s": subject})
        if res.has_next():
            raw = res.get_next()[0]
            sheet = raw if isinstance(raw, dict) else (
                _json_sire.loads(raw) if isinstance(raw, str) and raw.strip()
                else None)
            if isinstance(sheet, dict) and (
                    sheet.get("sire_cid") == viewer
                    or sheet.get("true_sire_cid") == viewer):
                return True
    except Exception as exc:
        print(f"[handshake] vampire sire read skipped: {exc}")
    return False


def feeding_open(conn, verb, offerer, answerer):
    """THE ONE GATE for the feeding verbs. `offerer` / `answerer`: dicts or
    cids.
      ask_drink   the offerer is a vampire, and the answerer is a mortal or a
                  vampire the offerer KNOWS (blood-sharing)
      offer_neck  the answerer is a vampire and the offerer KNOWS it
                  (mortal-to-vampire or vampire-to-vampire blood-sharing)
    Any other verb: True (not this gate's business)."""
    from db import contact_engine as ce
    verb = ce.canonical_what(verb)
    if verb not in ce.FEEDING_VERBS:
        return True
    a_id = offerer.get("id") if isinstance(offerer, dict) else offerer
    b_id = answerer.get("id") if isinstance(answerer, dict) else answerer
    if not a_id or not b_id or a_id == b_id:
        return False
    a_v = is_vampire_soul(conn, offerer)
    b_v = is_vampire_soul(conn, answerer)
    if verb == "ask_drink":
        return a_v and (not b_v or knows_vampire(conn, a_id, b_id))
    return b_v and knows_vampire(conn, a_id, b_id)


def _settle_feeding(conn, out, offerer, answerer, now_min, *, locations,
                    tag):
    """offer_neck / ask_drink, ACCEPTED: crime_actions.bite(willing=True,
    kind="drain") — no dice, no debuff, no crime (the bite's own `willing`
    law) — and a small warmth each way. No pose is begun. `out["bite"]`
    carries the bite's result and `out["events"]` its journal lines."""
    ce = _ce()
    verb = out["verb"]
    a_id, b_id = offerer.get("id"), answerer.get("id")
    a_nm = offerer.get("name") or "Someone"
    b_nm = answerer.get("name") or "someone"
    out["who"] = a_id
    if not feeding_open(conn, verb, offerer, answerer):
        out["line"] = ce.deed_line(verb, a_nm, b_nm, "not_known")
        print(f"[{tag}] {verb} refused by the gate: {a_nm} -> {b_nm}")
        return out
    biter, victim = (a_id, b_id) if verb == "ask_drink" else (b_id, a_id)
    room = (locations or {}).get(biter)
    if not room or (locations or {}).get(victim) != room:
        out["line"] = ce.deed_line(verb, a_nm, b_nm, "not_known")
        print(f"[{tag}] {verb} refused: the two are not in one room")
        return out
    events = []
    try:
        from db import crime_actions
        res = crime_actions.bite(conn, biter, victim, "drain", room,
                                 int(now_min), events, blocked=None,
                                 willing=True, locations=locations)
    except Exception as exc:
        res = {"ok": False, "reason": str(exc)}
    out["bite"] = dict(res or {})
    out["events"] = list(events)
    if not (res or {}).get("ok"):
        if (res or {}).get("reason") == "not enough blood to spare":
            recip_nm, donor_nm = (
                (a_nm, b_nm) if verb == "ask_drink" else (b_nm, a_nm))
            out["line"] = f"*{donor_nm} has too little blood to spare for {recip_nm}.*"
        else:
            out["line"] = ce.deed_line(verb, a_nm, b_nm, "not_known")
        print(f"[{tag}] {verb}: the bite was refused "
              f"({(res or {}).get('reason')})")
        return out
    try:
        import dialogue_actions as _dax
        _dax._apply_stat(conn, a_id, b_id, "opinion", FEEDING_OPINION)
        _dax._apply_stat(conn, b_id, a_id, "opinion", FEEDING_OPINION)
    except Exception as exc:
        print(f"[{tag}] feeding warmth skipped: {exc}")
    out.update(done=True, style="done",
               line=ce.deed_line(verb, a_nm, b_nm, "accepted"))
    print(f"[{tag}] {verb}: {b_nm} takes it from {a_nm} — a willing drink")
    return out


def _ie_bind_verbs():
    """The lasting binds intimacy may lie on (arm-in-arm lives in a follow
    note and cannot carry a flag: be_intimate from an arm walk begins an
    embrace)."""
    from db import bind_rules
    return set(bind_rules.BIND_VERBS) - {"arm"}


def _settle_intimacy(conn, out, offerer, answerer, now_min, *, locations,
                     by, tag, begun, player_id=None, sess=None):
    """be_intimate, accepted: the flag on the pair's shared bind, or an
    intimate embrace begun. The pose stays whatever it was."""
    ce = _ce()
    from db import idle_engine as _ie
    a_id, b_id = offerer.get("id"), answerer.get("id")
    a_nm = offerer.get("name") or "Someone"
    b_nm = answerer.get("name") or "someone"
    held = shared_bind(a_id, b_id)
    # bf1107c M1 (user 11-07: two men traded be_intimate four times on one
    # embrace): a hold that is already intimate or a coupling takes no second
    # be_intimate - quietly, no effects, no line. The menu no longer offers it;
    # this is the backstop for a model that names it anyway.
    if held is not None and (held.get("intimate")
                             or held.get("nature") in ("intimate", "coupling")):
        out.update(done=False, who=a_id, line="", style="declined")
        print(f"[{tag}] be_intimate ignored: the hold is already intimate")
        return out
    if held is None or held.get("verb") not in _ie_bind_verbs():
        # An arm walk between the pair is replaced by the embrace (chip
        # audit 2026-10-12: both stores stayed alive).
        _ie.end_holds_between(conn, a_id, b_id, now_min, poses=False)
        _ie.begin_pose(conn, "embrace", [a_id, b_id], now_min, locations,
                       by_cid=a_id)
    # A coupling asked for intimacy stays a coupling (never a downgrade).
    if (_ie.pose_of(a_id) or {}).get("nature") != "coupling":
        _ie.set_pose_nature(a_id, "intimate")
    # A plain lie beside made intimate lies in each other's arms (bed-council
    # B2.7), as the same intimacy begun from unheld rest does (begin_pose).
    _ie.born_shape(conn, [a_id, b_id], now_min, a_id)
    try:
        begin_intimacy(conn, a_id, b_id, now_min, begun=begun)
    except Exception as exc:
        print(f"[{tag}] intimacy effects skipped: {exc}")
    try:
        from db import lovers
        lovers.on_intimacy(conn, a_id, b_id, now_min)
    except Exception as exc:
        print(f"[{tag}] lovers on_intimacy skipped: {exc}")
    try:
        from db import deeds as _deeds_t
        _deeds_t.intimacy_traits(conn, a_id, b_id)   # seen or not (user 10-30)
    except Exception as exc:
        print(f"[{tag}] intimacy traits skipped: {exc}")
    if sess is not None and getattr(sess, "bed_rolled_with", None) is not None:
        if not player_id and not getattr(sess, "has_player", False) and getattr(sess, "player_id", None) is None:
            # W4-fix (A5): record both souls individually (never "a|b", which
            # conceive() reserves as the conception-already-rolled key).
            sess.bed_rolled_with.add(a_id)
            sess.bed_rolled_with.add(b_id)
    now = _ie.pose_of(a_id) or {"verb": "embrace"}
    _on = {}
    for c in (a_id, b_id):
        o = (_ie.pose_of(c) or {}).get("on")
        if o:
            _on[c] = o
    out["pose_engaged"] = {"verb": now.get("verb"), "partners": [a_id, b_id],
                           "by": by, "lasting": True, "intimate": True,
                           "nature": now.get("nature") or "intimate",
                           "variant": now.get("variant"),
                           "variant_by": now.get("variant_by"),
                           "moved_by": now.get("moved_by"), "on": _on,
                           "approach_by": now.get("approach_by")}
    from db import pose_churn as _pc_bi
    _pc_bi.note("engaged", out["pose_engaged"])   # the ordered churn
    out.update(done=True, who=a_id, style="done",
               line=ce.deed_line("be_intimate", a_nm, b_nm, "accepted"))
    print(f"[{tag}] {b_nm} takes intimacy from {a_nm} "
          f"(on {now.get('verb')})")
    # bf1107 U4: the room's bystanders react (user 11-07)
    from db import pda_reaction as _pda; _pda.react(conn, a_id, b_id, "intimate", now_min, locations=locations, player_id=player_id)
    return out


def _settle_lie_together(conn, out, offerer, answerer, now_min, *,
                         locations, player_id, sess, rolled, by, tag,
                         mode=None, begun=None):
    """lie_together (the child deed), accepted: only inside a hold the gate
    opens (lie_together_open: an intimate one; under fade, any); the pose they hold
    STAYS (no bed); the bind's nature becomes COUPLING. The child
    roll is NOT here: it waits for the coupling's end (a `finish` let-go, the
    parley closing, leaving together — db/bind_gate.end_coupling)."""
    ce = _ce()
    from db import idle_engine as _ie
    a_id, b_id = offerer.get("id"), answerer.get("id")
    a_nm = offerer.get("name") or "Someone"
    b_nm = answerer.get("name") or "someone"
    held = shared_bind(a_id, b_id)
    # bf1107c M1 (user 11-07): intercourse (penis in vagina, may get a child)
    # is only between a man and a woman; two of one sex have be_intimate as
    # their full act. The menu does not offer it; this is the backstop - a
    # plain refusal line, nothing settles.
    if not opposite_sex(conn, a_id, b_id):
        out["line"] = ce.deed_line("lie_together", a_nm, b_nm, "same_sex")
        out["who"] = a_id
        print(f"[{tag}] lie_together refused: not a man and a woman")
        return out
    # THE ONE GATE (lie_together_open): play -> an intimate hold only; fade
    # -> any hold they share. The refusal and its line stand for a no.
    if not lie_together_open(held, mode):
        out["line"] = ce.deed_line("lie_together", a_nm, b_nm,
                                   "not_intimate")
        out["who"] = a_id
        print(f"[{tag}] lie_together refused: not an intimate bind")
        return out
    # NO BED (user 11-05): lie_together is entering her, not lying down. The
    # pair keep whatever pose they hold - standing, seated, kneeling, lying.
    # Only the hold's nature changes (coupling); with no embrace-able hold
    # at all the same intimate embrace be_intimate would begin is begun.
    if held is None or held.get("verb") not in _ie_bind_verbs():
        _ie.end_holds_between(conn, a_id, b_id, now_min, poses=False)
        _ie.begin_pose(conn, "embrace", [a_id, b_id], now_min, locations,
                       by_cid=a_id)
        held = _ie.pose_of(a_id) or held
    # Read BEFORE the nature changes below: `held` may be the live record.
    _was_intimate = bool(held and held.get("nature") == "intimate")
    _ie.set_pose_nature(a_id, "coupling")
    _ie.born_shape(conn, [a_id, b_id], now_min, a_id)   # B2.7, as above
    now = _ie.pose_of(a_id) or held
    _on = {}
    for c in (a_id, b_id):
        o = (_ie.pose_of(c) or {}).get("on")
        if o:
            _on[c] = o
    out["pose_engaged"] = {"verb": now.get("verb"), "partners": [a_id, b_id],
                           "by": by, "lasting": True, "intimate": True,
                           "nature": "coupling",
                           "variant": now.get("variant"),
                           "variant_by": now.get("variant_by"),
                           "moved_by": now.get("moved_by"), "on": _on,
                           "approach_by": now.get("approach_by")}
    from db import pose_churn as _pc_lt
    _pc_lt.note("engaged", out["pose_engaged"])   # the ordered churn
    out.update(done=True, who=a_id, style="done",
               line=ce.deed_line("lie_together", a_nm, b_nm, "accepted"))
    try:
        key = "|".join(sorted((a_id, b_id)))
        already_intimate = ((begun is not None and key in begun)
                            or _was_intimate)
        if not already_intimate:
            begin_intimacy(conn, a_id, b_id, now_min, begun=begun)
    except Exception as exc:
        print(f"[{tag}] intimacy effects skipped: {exc}")
    try:
        from db import lovers
        # a BED: between two with no tie it opens the one-night matter
        # (deed reactions P3) instead of making lovers on the act
        lovers.on_intimacy(conn, a_id, b_id, now_min, bed=True)
    except Exception as exc:
        print(f"[{tag}] lovers on_intimacy skipped: {exc}")
    try:
        from db import deeds as _deeds_t
        _deeds_t.intimacy_traits(conn, a_id, b_id)   # seen or not (user 10-30)
    except Exception as exc:
        print(f"[{tag}] intimacy traits skipped: {exc}")
    if sess is not None and getattr(sess, "bed_rolled_with", None) is not None:
        if not player_id and not getattr(sess, "has_player", False) and getattr(sess, "player_id", None) is None:
            # W4-fix (A5): record both souls individually (never "a|b", which
            # conceive() reserves as the conception-already-rolled key).
            sess.bed_rolled_with.add(a_id)
            sess.bed_rolled_with.add(b_id)
    print(f"[{tag}] {b_nm} lies together with {a_nm}")
    # bf1107 U4: the room's bystanders react (user 11-07)
    from db import pda_reaction as _pda; _pda.react(conn, a_id, b_id, "coupling", now_min, locations=locations, player_id=player_id)
    return out


def release(conn, cid, now_min, player_id=None, finish=None, rolled=None):
    """`cid` lets go of whatever they hold: a held pose (both sides end), or
    an arm walk — theirs (a follow note abreast), or, for the player, every
    soul walking arm in arm at his side.

    A COUPLING's end takes a choice (`finish`: "finish" | "withdraw"; None
    is a withdraw) — the MAN's to make: a woman's let-go counts as a
    withdraw. db/bind_gate.end_coupling rolls (once per partner per talk —
    `rolled`): a finish at full probability, a withdraw at
    WITHDRAW_CONCEPTION_FACTOR of it. A tender or intimate hold never rolls.

    -> {"verb", "partners", "nature", "finish", "conceived"} or None when
    nothing was held."""
    from db import idle_engine as _ie
    rel = _ie.end_pose(conn, cid, now_min, reason="released")
    if rel:
        # chip audit 2026-10-12: a let-go ends BOTH stores for the pair - an
        # arm note still running between them (an embrace begun over an arm
        # walk) outlived the release and the pair walked on.
        for _p in rel["partners"]:
            if _p != cid:
                _ie.end_holds_between(conn, cid, _p, now_min, poses=False)
        out = {"verb": rel["verb"], "partners": rel["partners"],
               "nature": rel.get("nature") or "tender", "finish": None,
               "conceived": None}
        if out["nature"] == "coupling":
            from db import bind_gate
            how = "finish" if finish == "finish" else "withdraw"
            out["finish"] = how
            if bind_gate.coupling_man(conn, rel["partners"]) != cid:
                how = "withdraw"
                out["finish"] = how
            out["conceived"] = bind_gate.end_coupling(
                conn, rel, how, now_min, player_id=player_id, rolled=rolled,
                ender_cid=cid)
        return out
    fw = ((_ie._notes.get(cid) or {}).get("follow") or {})
    if fw.get("abreast"):
        partner = fw.get("t_cid")
        _ie._end_follow(conn, cid, now_min, note="let go of the arm")
        # ...and a pose entry between the same pair (the other store).
        if partner:
            _ie.end_holds_between(conn, cid, partner, now_min, arms=False)
        return {"verb": "arm", "partners": [cid] + ([partner] if partner
                                                     else [])}
    # An arm LEADER lets go (walk-together P1): the player, or - NPC<->NPC -
    # whoever the abreast notes name. Today only the follower or the lord
    # could end it.
    walkers = [c for c, n in list(_ie._notes.items())
               if n and (n.get("follow") or {}).get("abreast")
               and (n.get("follow") or {}).get("t_cid") == cid]
    for c in walkers:
        _ie._end_follow(conn, c, now_min,
                        note=("the lord let go of the arm"
                              if player_id and cid == player_id
                              else "my companion let go of my arm"))
    if walkers:
        return {"verb": "arm", "partners": [cid] + walkers}
    return None


def release_pair(conn, a_cid, b_cid, now_min, player_id=None, finish=None,
                 rolled=None):
    """`a` lets go of `b` - and ONLY `b` (chip audit 2026-10-12): the hold the
    PAIR share, in either store (a _held_poses entry through `release`, so a
    coupling's end keeps its choice and roll; an abreast arm note either way
    round). A hold `a` has with a third soul is not touched, which `release`
    (whose first hit is whatever `a` holds) cannot promise. The NPC acts that
    end a walk out loud (parley_turn: [follow off], a bare leave, a [follow]
    from a stationary hold) come through here.

    -> release's shape ({"verb", "partners", ...}) or None when the pair
    held nothing."""
    from db import idle_engine as _ie
    e = _ie._held_poses.get(a_cid)
    if e and b_cid in (e.get("partners") or []):
        return release(conn, a_cid, now_min, player_id=player_id,
                       finish=finish, rolled=rolled)
    verb = _ie.walking_holds_of(a_cid).get(b_cid)
    if _ie.end_holds_between(conn, a_cid, b_cid, now_min, poses=False):
        return {"verb": verb or "arm", "partners": [a_cid, b_cid]}
    return None


# ---------------------------------------------------------------------------
# NPC -> NPC offers waiting for the target's own turn
# ---------------------------------------------------------------------------

def _offers(sess):
    try:
        d = getattr(sess, "pending_offers", None)
    except Exception:
        d = None
    if d is None:
        d = {}
        try:
            setattr(sess, "pending_offers", d)
        except Exception:
            pass
    return d


def hold_offer(sess, target_cid, verb, actor_cid, actor_name,
               place_id=None, place_name=None, amount=None, drawn_in=False):
    """(`drawn_in`: the target was a bystander the offer itself drew into the
    talk; the bid round then owes her the floor before the offer lapses.)
    An NPC's offer at another member of the talk waits for that member's
    own next turn (the deed menu's offer_to_me). A `walk` offer carries the
    place it proposes (plans/walk-together.md P2); an `arm_wrestle` carries
    its stake (`amount`, pence, 0 = pride) so the answerer's grammar lock and
    the settle both see it."""
    rec = {
        "verb": verb, "actor_cid": actor_cid, "actor_name": actor_name,
        "target_cid": target_cid,
        "place_id": place_id, "place_name": place_name,
        "turn": int(getattr(sess, "turn_count", 0) or 0)}
    if amount is not None:
        rec["amount"] = max(0, int(amount))
    if drawn_in:
        rec["drawn_in"] = True
    _offers(sess)[target_cid] = rec


def take_offer(sess, target_cid):
    """The offer waiting for `target_cid`, removed — None when there is none
    or it waited too long (lapsed, logged)."""
    d = _offers(sess)
    off = d.pop(target_cid, None)
    if not off:
        return None
    age = int(getattr(sess, "turn_count", 0) or 0) - int(off.get("turn") or 0)
    if age > OFFER_WAIT_TURNS:
        print(f"[handshake] the {off.get('verb')} offered to {target_cid} "
              f"lapsed unanswered")
        return None
    return {"verb": off["verb"], "target_cid": target_cid,
            "actor_cid": off["actor_cid"], "actor_name": off["actor_name"],
            "place_id": off.get("place_id"),
            "place_name": off.get("place_name"),
            "amount": off.get("amount")}
