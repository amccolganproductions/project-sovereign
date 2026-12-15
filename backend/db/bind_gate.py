"""The bind gate — THE ONE PLACE a change of body meets a lasting hold.

db/bind_rules.py holds the approved table as data; this module enforces it.
Every lane that changes a bound body's posture, facing, shape or place comes
here:

  act_engine.perform_act   every posture verb (sit/lie/kneel/stand and the
                           stations warm/gaze/work), for the player's tokens,
                           an NPC's structured `acts`, the right-click
                           /api/act and the prose lanes. `pre()` refuses a
                           blocked change before the ledger is touched (and
                           routes an ASTRIDE sit, which claims no furnishing,
                           to `astride()`); `after()` enacts the effect once
                           the mover's own act has truly landed.
  face()                   the `face` act (player token, NPC act): turn away
                           / face them, inside or outside a bind.
  shift()                  the `shift` act: a positional variant valid in the
                           hold's context (lap / lying / standing / kneeling),
                           directional (the mover may become the holder) and
                           gated by the hold's nature.
  place()                  the `place` act (the wheel's Pose tab): stand in
                           front of / behind / beside another body, or lie so
                           when the two lie together. While HELD it is the
                           same-named shift, or ends the hold first - a
                           placement is never attached to a held soul.
  moved()                  walking off (approach someone else, withdraw, go)
                           and leaving the room — the lanes that move a body
                           without a posture verb.
  struck()                 a blow ends the striker's hold (moved(...,
                           "strike")) and the struck soul's (this).
  end_coupling()           a COUPLING's end: the child roll on a `finish`
                           (a let-go that chose it, the parley closing,
                           leaving together), none on a withdraw or a break.
  close_couplings()        the parley / scene closing: every coupling of its
                           souls ends as a finish.

Handshake's own bed moves and the partner moves this module makes itself pass
`bind_check=False` to perform_act: they ARE the bind's doing, not a change
to it.

THE OUTCOME (after / moved / face / shift return one, or None):

  {"verb"        the bind's verb (embrace, kiss, ...)
   "change"      the change (bind_rules.CHANGES, or "shift")
   "effect"      both | solo | ends | blocked
   "variant"     the shape the hold takes now (bind_rules.VARIANTS) or None
   "nature"      tender | intimate | coupling
   "partners"    every participant, the mover first
   "deeds"       [handshake.deed(...)] — the turn's `deeds` entries
   "lines"       the same lines, bare (the record / beats)
   "pose_engaged"  wire block for a hold that continues in a new shape
   "pose_broken"   wire block for a hold that ended
   "moved"       [{"cid", "pose"}] — partner bodies this change moved
   "conceived"   a coupling's end: the mother's cid or None
   "why"         a reason when a `both` fell back (no_room, no_place)}
"""
from db import bind_rules


def _ie():
    from db import idle_engine
    return idle_engine


def _names(conn, cids):
    """{cid: (name, roles)} straight off the graph (true names: the deeds
    list carries true names and the wire masks them)."""
    out = {}
    for c in cids:
        if not c:
            continue
        try:
            res = conn.execute(
                "MATCH (c:Character {id: $id}) RETURN c.name, c.roles",
                {"id": c})
            if res.has_next():
                nm, roles = res.get_next()
                out[c] = (nm or "someone", list(roles or []))
        except Exception:
            pass
    return out


def _name_of(conn, cid, default="someone"):
    return (_names(conn, [cid]).get(cid) or (default,))[0] if cid \
        else default


def debug_conceived(conn, mother_cid):
    """The parley turn's DEBUG field (user 11-05): {"mother": cid, "name": as the player knows her}
    when a lie together just got a child, else None. The client shows it in debug only."""
    # bf1107 A-CONCEIVE-2 (user: the debug line said nothing when the roll
    # failed): a FAILED player roll reports too, {attempted, conceived, name}.
    # The roll itself lives in handshake.conceive, which notes the attempt
    # (handshake.pop_player_roll); a mother passed in wins.
    try:
        from db import handshake
        note = handshake.pop_player_roll()
    except Exception:
        note = None
    # A caller that never heard the answer (main._debug_conceived_any) reads
    # it off the roll's own note.
    mother_cid = mother_cid or (note or {}).get("got")
    if mother_cid:
        return {"attempted": True, "conceived": True, "mother": mother_cid,
                "name": _name_of(conn, mother_cid)}
    if not note:
        return None
    return {"attempted": True, "conceived": False, "mother": None,
            "name": _name_of(conn, note.get("partner"))}


def _now(conn, now_min):
    if now_min is not None:
        return now_min
    from db import drama_engine
    return drama_engine.now_abs(conn)


def _locations():
    try:
        import mainref
        M = mainref.live_main()
        return getattr(M, "character_locations", None) or {}
    except Exception:
        return {}


def _player_rolled():
    """The player's talk's once-per-partner set (main.bed_rolled_with)."""
    try:
        import mainref
        return getattr(mainref.live_main(), "bed_rolled_with", None)
    except Exception:
        return None


def bound_pose(cid):
    """The hold `cid` is in, as the table sees it: idle_engine.pose_of, or —
    for the soul LEADING an arm walk, whom pose_of does not answer (the
    follow note lives on the follower) — {"verb": "arm", "partners": [the
    walkers]}. None when nothing the table governs is held."""
    ie = _ie()
    try:
        p = ie.pose_of(cid)
    except Exception:
        p = None
    if p and p.get("verb") in bind_rules.TABLE:
        return p
    try:
        walkers = sorted(
            c for c, n in list(ie._notes.items())
            if n and (n.get("follow") or {}).get("abreast")
            and (n.get("follow") or {}).get("t_cid") == cid)
    except Exception:
        walkers = []
    if walkers:
        return {"verb": "arm", "partners": walkers, "variant": None,
                "variant_by": None, "moved_by": None, "on": None,
                "nature": "tender", "intimate": False}
    return None


def _book_rec(conn, cid, now_min):
    try:
        from db import pose_book
        return pose_book.get(conn, cid, now_min)
    except Exception:
        return None


def _bed_of(conn, cid, now_min):
    """The bare asset id of the bed `cid` lies (or sits) on, else None."""
    from db import pose_book, posture
    rec = _book_rec(conn, cid, now_min)
    if not rec:
        return None
    base, _s = pose_book.split_slot(rec.get("station"))
    if not base:
        return None
    if rec.get("verb") in ("lie", "sit") \
            or posture.furniture_kind(rec.get("name")) == "rest":
        return base
    return None


def posture_now(conn, cid, now_min):
    """The stance a body holds right now, from the book (and a lap or an
    astride seat, which claim no furnishing)."""
    from db import posture
    p = None
    try:
        p = _ie().pose_of(cid)
    except Exception:
        p = None
    if p and p.get("on"):
        return "seat"
    rec = _book_rec(conn, cid, now_min)
    if not rec:
        return "stand"
    if rec.get("verb"):
        return posture.ACT_STANCES.get(rec.get("verb")) or "stand"
    return posture.furniture_kind(rec.get("name")) or "stand"


def _lap_map(cid):
    """{sitter: host} for the hold `cid` is in (who sits on whom)."""
    ie = _ie()
    e = ie._held_poses.get(cid) or {}
    out = {}
    for c in [cid] + list(e.get("partners") or []):
        on = (ie._held_poses.get(c) or {}).get("on")
        if on:
            out[c] = on
    return out


# ---------------------------------------------------------------------------
# Plan / pre / after — the posture verbs (act_engine.perform_act)
# ---------------------------------------------------------------------------

def plan(conn, cid, act, target=None, now_min=None):
    """What a posture `act` (onto `target`, an asset dict or None) by `cid`
    would do to their hold. -> None (nothing held, or no posture verb) or
    {"pose", "verb", "change", "effect", "variant", "nature"}."""
    if bind_rules.ACT_CHANGE.get(act) is None:
        return None
    pose = bound_pose(cid)
    if not pose:
        return None
    verb = pose.get("verb")
    now_min = _now(conn, now_min)
    bed = _bed_of(conn, cid, now_min) if verb in bind_rules.BED_BINDS else None
    change = bind_rules.change_for(act, target_id=(target or {}).get("id"),
                                   bed_id=bed, bind_verb=verb)
    partner = next(iter(pose.get("partners") or []), None)
    p_post = None
    beside = None
    if change in ("sit", "kneel") and partner:
        # THE PAIR POSES (bind_rules.PAIR_POSES) are measured against the
        # partner's stance NOW. A partner sitting on the MOVER's own lap is
        # seated on nothing once he moves: she counts as standing.
        if (_ie().pose_of(partner) or {}).get("on") == cid:
            p_post = "stand"
        else:
            p_post = posture_now(conn, partner, now_min)
        if change == "sit" and p_post == "seat" and target:
            _st, beside = _seat_stance(conn, cid, partner, target, now_min)
            p_post = _st or p_post
    nature = pose.get("nature") or "tender"
    r = bind_rules.rule(verb, change, nature=nature,
                        variant=pose.get("variant"), partner_posture=p_post)
    # `slot`: the place NEXT to her a sit beside takes (BA2 blocker 3: the
    # mover's own claim took the first free one, the far end of a bench).
    return {"pose": pose, "verb": verb, "change": change,
            "effect": r["effect"], "variant": r["variant"],
            "nature": nature, "by": r.get("by") or "mover",
            "slot": beside if r["variant"] == "beside" else None}


def _seat_stance(conn, cid, partner, target, now_min):
    """A sit onto the furnishing the seated PARTNER is on (rev_bed R12(3)):
    "seat_shared" when a place beside her is free (a bench, a bed's edge),
    "seat_full" when none is (her single chair) - bind_rules.PAIR_POSES.
    None when the sit is onto another furnishing, or she sits on no
    furnishing (a lap, the floor). -> (stance, the free slot beside her)."""
    from db import pose_book
    rec = _book_rec(conn, partner, now_min) or {}
    base, _slot = pose_book.split_slot(rec.get("station"))
    if not base or base != (target or {}).get("id"):
        return None, None
    # She is the one seated there: a free place beside HER for the mover.
    slot = _free_slot_beside(conn, target, partner, cid, now_min)
    return ("seat_shared", slot) if slot else ("seat_full", None)


def pre(conn, cid, act, target=None, now_min=None):
    """Before a posture act: the plan, or None. `blocked` = the caller
    refuses (act_engine._refuse's shape, bind_rules.blocked_line); variant
    `astride` = the caller hands the act to astride() (no claim)."""
    try:
        return plan(conn, cid, act, target, now_min)
    except Exception as exc:
        print(f"[bind] plan skipped for {cid}: {exc}")
        return None


def _outcome(p, mover_cid):
    partners = [c for c in (p["pose"].get("partners") or []) if c != mover_cid]
    return {"verb": p["verb"], "change": p["change"], "effect": p["effect"],
            "variant": p["variant"],
            "nature": p.get("nature") or p["pose"].get("nature") or "tender",
            "partners": [mover_cid] + partners,
            "deeds": [], "lines": [], "pose_engaged": None,
            "pose_broken": None, "moved": [], "conceived": None, "why": None}


def _say(out, who, line, style="done"):
    if not line:
        return
    from db import handshake
    out["deeds"].append(handshake.deed(who, line, style))
    out["lines"].append(line)


def coupling_man(conn, cids):
    """The man of a man-and-woman coupling (lifecycle_engine.coupling_man —
    attempt_conception's own reading of sex), else None."""
    parts = list(cids or [])
    if len(parts) < 2:
        return None
    try:
        from db import lifecycle_engine
        return lifecycle_engine.coupling_man(conn, parts[0], parts[1])
    except Exception:
        return None


def chooses_finish(conn, cid):
    """True when `cid` is the MAN of a coupling he is in — the one whose
    ending of it is a choice (withdraw | finish). Only his ending can make a
    child; a woman's let-go ends it as a withdraw."""
    pose = bound_pose(cid)
    if not pose or (pose.get("nature") or "tender") != "coupling":
        return False
    return coupling_man(conn, [cid] + list(pose.get("partners") or [])) \
        == cid


def end_coupling(conn, rel, how, now_min=None, player_id=None, rolled=None,
                 ender_cid=None):
    """A COUPLING has ended (`rel` = end_pose's record). `how`:
      finish    the child roll at full probability
      withdraw  the same roll at WITHDRAW_CONCEPTION_FACTOR of it, seeded
                apart (`|withdraw`)
      broken    (a blow, a walk off, a third soul) no roll
    `ender_cid`: whose let-go ended it — only the MAN's ending is his choice;
    anyone else's (the woman's) counts as a withdraw. None = no one's choice
    (the parley closing, leaving together): `how` stands.
    Only a man-and-woman coupling ever rolls (coupling_man; the rest never
    reach the dice). The roll itself: the player's through handshake.conceive
    (attempt_conception, PLAYER_ACT_P, once per partner per talk: `rolled`,
    default the player's talk's set); between two NPCs
    lifecycle_engine.consummate (once per pair per talk).
    -> the mother's cid or None. Never raises."""
    if not rel or (rel.get("nature") or "tender") != "coupling" \
            or how not in ("finish", "withdraw"):
        return None
    parts = list(rel.get("partners") or [])
    if len(parts) < 2:
        return None
    man = coupling_man(conn, parts)
    if man is None:
        print(f"[bind] coupling of {parts} ends: no man and woman, no roll")
        return None
    if ender_cid is not None and ender_cid != man:
        how = "withdraw"
    a, b = parts[0], parts[1]
    if rolled is None and player_id and player_id in (a, b):
        rolled = _player_rolled()
    try:
        from db import handshake, lifecycle_engine
        factor = (1.0 if how == "finish"
                  else lifecycle_engine.WITHDRAW_CONCEPTION_FACTOR)
        return handshake.conceive(conn, a, b, _now(conn, now_min), player_id,
                                  rolled, tag=f"coupling:{how}",
                                  factor=factor)
    except Exception as exc:
        print(f"[bind] coupling roll skipped: {exc}")
        return None


def release_line(conn, rel, mover_name, other_name):
    """The line a hold's end by let-go leaves: a coupling's by its finish
    (bind_rules.coupling_end_line), any other hold's released line."""
    if (rel or {}).get("nature") == "coupling":
        return bind_rules.coupling_end_line(rel.get("finish") or "withdraw",
                                            mover_name, other_name)
    from db import contact_engine as ce
    stays = _still_down(conn, (rel or {}).get("partners") or [])
    if stays:
        return ce.stay_down_line(stays, mover_name, other_name)
    return ce.deed_line((rel or {}).get("verb"), mover_name, other_name,
                        "released")


def _still_down(conn, partners):
    """'lying' / 'seated' when the pair are still booked on a furnishing after
    the hold ends (both lying -> lying; otherwise seated if both are down), else
    None. Pure read of the pose book."""
    try:
        from db import pose_book, drama_engine as de
        now = de.now_abs(conn)
        kinds = []
        for cid in partners or []:
            rec = pose_book.peek(conn, cid, now)
            v = str((rec or {}).get("verb") or "")
            if not v and (rec or {}).get("station"):
                # a schedule / assigned booking: no verb, its furnishing says it
                from db import posture as _po_sd
                v = {"rest": "lie", "seat": "sit"}.get(
                    _po_sd.furniture_kind(rec.get("name")), "")
            kinds.append("lying" if v in ("lie", "rest", "sleep")
                         else "seated" if v in ("sit", "seat") else "")
        if len(kinds) < 2 or not all(kinds):
            return None
        return "lying" if all(k == "lying" for k in kinds) else "seated"
    except Exception:
        return None


def _end(conn, out, mover, now_min, player_id=None, why=None,
         how="broken", rolled=None):
    """The hold breaks: both sides (or the arm walk), with its line. A
    coupling broken this way (`how` = broken) rolls nothing."""
    from db import contact_engine as ce
    from db import handshake
    ie = _ie()
    rel = None
    try:
        rel = ie.end_pose(conn, mover["id"], now_min,
                          reason=f"bind:{out['change']}")
        if rel is not None:
            # chip audit 2026-10-12: a hold lives in two stores; an arm note
            # between the same pair outlived the pose it was ended with.
            for _p in rel.get("partners") or []:
                if _p != mover["id"]:
                    ie.end_holds_between(conn, mover["id"], _p, now_min,
                                         poses=False)
        if rel is None:
            rel = handshake.release(conn, mover["id"], now_min,
                                    player_id=player_id)
    except Exception as exc:
        print(f"[bind] end skipped: {exc}")
    out["effect"] = "ends"
    out["variant"] = None
    if rel is None:
        return out
    others = [c for c in rel.get("partners") or [] if c != mover["id"]]
    other_nm = _name_of(conn, others[0], "the other") if others \
        else "the other"
    if (rel.get("nature") or "tender") == "coupling":
        out["conceived"] = end_coupling(conn, rel, how, now_min,
                                        player_id=player_id, rolled=rolled)
        _say(out, mover["id"], bind_rules.coupling_end_line(
            "finish" if how == "finish" else "end", mover.get("name"),
            other_nm))
    else:
        _say(out, mover["id"], ce.deed_line(rel["verb"], mover.get("name"),
                                            other_nm, "released"))
    from db import body_truth
    out["pose_broken"] = body_truth.broken_dict(
        conn, rel, why or out["change"], partners=[mover["id"]] + others,
        now_min=now_min)
    return out


def _approach_by_of(partners):
    for c in (partners or []):
        try:
            a = (_ie().pose_of(c) or {}).get("approach_by")
        except Exception:
            a = None
        if a:
            return a
    return None


def _engaged(out, by_cid, on=None, moved_by=None):
    # `variant_by` is the body in the shape's role 0; `moved_by` the body that
    # acted (the mover, first of the partners, unless named).
    _mover = moved_by or next(iter(out.get("partners") or []), None) \
        or by_cid
    out["pose_engaged"] = {
        "verb": out["verb"], "partners": list(out["partners"]),
        "by": "bind", "lasting": True, "variant": out["variant"],
        "variant_by": by_cid, "moved_by": _mover, "on": dict(on or {}),
        # who-moves audit 2026-10-12: the hold's offerer rides every block.
        "approach_by": _approach_by_of(out.get("partners")),
        "nature": out.get("nature") or "tender",
        "intimate": bind_rules.is_intimate(out.get("nature")),
        "change": out["change"], "moved": list(out["moved"])}
    # In the request's ordered churn (db/pose_churn), where it happened.
    from db import pose_churn
    pose_churn.note("engaged", out["pose_engaged"])


def _partner_act(conn, partner, act, *, target=None, slot=None, sess=None,
                 in_parley=True, ground=None):
    import act_engine
    if ground and target is None:
        # The bare floor (a floor bed plan, chip audit 2026-10-12): no
        # furnishing, the ground noun - without it a floor lie is refused
        # and the hold the table keeps was dropped.
        return act_engine.perform_act(
            conn, partner, act, target=None, in_parley=in_parley,
            source="bracket", sess=sess, bind_check=False, bill=False,
            ground=ground)
    return act_engine.perform_act(
        conn, partner, act, target=target, in_parley=in_parley,
        source="bracket", sess=sess, slot=slot, bind_check=False, bill=False)


def astride(conn, mover, p, now_min=None):
    """The ASTRIDE sit (intimate, the partner lying): no furnishing is
    claimed — the mover sits on the partner. -> an act-shaped result
    (act_engine._finish's keys) carrying `bind`.
    Also the LAP a sit onto the seated partner's own single chair makes
    (rev_bed R12(3), PAIR_POSES seat_full): the mover sits on her lap, she
    the host (variant_by), claiming nothing — it was refused as taken."""
    now_min = _now(conn, now_min)
    mid = mover["id"]
    out = _outcome(p, mid)
    partner = out["partners"][1] if len(out["partners"]) > 1 else None
    pnm = _name_of(conn, partner)
    var = p.get("variant") or "astride"
    if var in bind_rules.LAP_VARIANTS and partner:
        return _onto_lap(conn, mover, out, partner, pnm, var, now_min)
    # The rider sits ON the partner, claiming no furnishing: a floor hold
    # releases any prior chair or bed (as the lap_* path does), and keeps the
    # schedule from seating her elsewhere.
    try:
        from db import pose_book
        pose_book.hold_floor(conn, mid, _locations().get(mid), "stand",
                             now_min, src="bracket")
        pose_book.drop_parley_pose(mid)
    except Exception as exc:
        print(f"[bind] astride floor hold skipped: {exc}")
    _ie().set_pose_variant(mid, "astride", by=mid,
                           on={mid: partner} if partner else None)
    line = bind_rules.variant_line("astride", mover.get("name"), pnm)
    _say(out, mid, line)
    _engaged(out, mid, on={mid: partner} if partner else None)
    # The line rides `bind` (its lines / deeds) alone: the act carries no
    # history_line of its own, so no caller records it twice.
    return {"ok": True, "refused": False, "act": "sit", "narration": None,
            "history_line": None, "minutes": 0, "roll": None,
            "pose": {"asset_id": None, "asset_name": None, "verb": "sit",
                     "station_id": None, "slot": None, "kind": "seat",
                     "on": partner, "variant": "astride"},
            "door": None, "overheard": None, "provoked": False,
            "events": [], "date": None, "time": None, "bind": out}


def _onto_lap(conn, mover, out, host, hnm, var, now_min):
    """astride()'s lap half: the mover onto the seated host's lap (she keeps
    her chair; the rider holds the floor, `on` = the host, as the table's
    own lap does in _after)."""
    mid = mover["id"]
    try:
        from db import pose_book
        pose_book.hold_floor(conn, mid, _locations().get(mid), "stand",
                             now_min, src="bracket")
        pose_book.drop_parley_pose(mid)
    except Exception as exc:
        print(f"[bind] lap floor hold skipped: {exc}")
    _ie().set_pose_variant(mid, var, by=host, on={mid: host}, moved=mid)
    out["variant"] = var
    # The lap's line names the HOST first ({a}'s lap), the rider second.
    _say(out, mid, bind_rules.variant_line(var, hnm, mover.get("name")))
    _engaged(out, host, on={mid: host}, moved_by=mid)
    return {"ok": True, "refused": False, "act": "sit", "narration": None,
            "history_line": None, "minutes": 0, "roll": None,
            "pose": {"asset_id": None, "asset_name": None, "verb": "sit",
                     "station_id": None, "slot": None, "kind": "seat",
                     "on": host, "variant": var},
            "door": None, "overheard": None, "provoked": False,
            "events": [], "date": None, "time": None, "bind": out}


def _release_walking(conn, out, mover, partner, verb, now_min):
    """End the walking hold (`verb`) between `mover` and `partner` - BOTH
    stores - and leave its released line on `out` (a `holds_released` entry
    too, for the wire). Never raises."""
    from db import contact_engine as ce
    ie = _ie()
    try:
        ie.end_holds_between(conn, mover["id"], partner, now_min)
    except Exception as exc:
        print(f"[bind] walking hold end skipped: {exc}")
    pnm = _name_of(conn, partner, "the other")
    _say(out, mover["id"], ce.deed_line(verb, mover.get("name") or "Someone",
                                        pnm, "released"))
    out.setdefault("holds_released", []).append(
        {"verb": verb, "partners": [mover["id"], partner]})
    if out.get("pose_broken") is None and out.get("pose_engaged") is None:
        from db import body_truth
        out["pose_broken"] = body_truth.broken_dict(
            conn, {"verb": verb}, out.get("change"), "tender",
            partners=[mover["id"], partner], now_min=now_min)


def after(conn, mover, p, act_result, *, target=None, sess=None,
          now_min=None, in_parley=True, player_id=None):
    """Enact a plan's effect once the mover's own posture act LANDED
    (`act_result["ok"]`, not a restated no-op). -> the outcome, or None.

    chip audit 2026-10-12: bound_pose answers ONE hold (the _held_poses one
    first), so a lord holding hands with one soul and walking arm in arm with
    another sat down with the arm walker still standing at his side. After
    the primary rule, any abreast arm left over ends when the move is a sit,
    lie or kneel - out loud."""
    out = _after(conn, mover, p, act_result, target=target, sess=sess,
                 now_min=now_min, in_parley=in_parley, player_id=player_id)
    if out is None or not p or p.get("change") not in ("sit", "lie", "kneel"):
        return out
    try:
        ie = _ie()
        mid = mover["id"]
        now_min = _now(conn, now_min)
        stray = [(c, "arm") for c, v in ie.walking_holds_of(mid).items()
                 if v == "arm"]
        for c, v in stray:
            _release_walking(conn, out, mover, c, v, now_min)
    except Exception as exc:
        print(f"[bind] stray arm end skipped: {exc}")
    return out


def _after(conn, mover, p, act_result, *, target=None, sess=None,
           now_min=None, in_parley=True, player_id=None):
    """after()'s primary rule - see after()."""
    if not p or not (act_result or {}).get("ok") \
            or (act_result or {}).get("note") == "already_posed":
        return None
    now_min = _now(conn, now_min)
    ie = _ie()
    mid = mover["id"]
    mnm = mover.get("name") or "Someone"
    out = _outcome(p, mid)
    eff, var, ch = p["effect"], p["variant"], p["change"]
    partners = out["partners"][1:]
    if eff == "ends":
        return _end(conn, out, mover, now_min, player_id=player_id)
    if eff == "blocked":
        return out   # the caller refused before the act; nothing to do
    info = _names(conn, partners)
    was_on = (p["pose"].get("on") or None)   # the mover sat on a lap
    if eff == "solo":
        # The mover alone; the hold keeps its (new) shape. A body getting off
        # a lap (to sit, kneel, stand) leaves the lap empty either way. A
        # PAIR POSE may name the PARTNER as its owner (she was kneeling when
        # he sat: she kneels before him) — the line is then hers.
        pc0 = partners[0] if partners else None
        pnm0 = (info.get(pc0) or ("someone",))[0] if pc0 else "someone"
        by = pc0 if (p.get("by") == "partner" and pc0) else mid
        ie.set_pose_variant(mid, var, by=by, moved=mid)
        if var:
            if by == mid:
                _say(out, mid, bind_rules.variant_line(var, mnm, pnm0,
                                                       change=ch))
            else:
                _say(out, pc0, bind_rules.variant_line(var, pnm0, mnm,
                                                       change=ch))
        _engaged(out, by, moved_by=mid)
        return out

    # --- both: the partner comes along -------------------------------------
    asset = target or {}
    on_map = {}
    for pc in partners:
        pnm, proles = info.get(pc) or ("someone", [])
        partner = {"id": pc, "name": pnm, "roles": proles}
        res = None
        if ch == "stand":
            _was_lap = bool((ie.pose_of(pc) or {}).get("on"))
            if not _was_lap and posture_now(conn, pc, now_min) == "stand":
                continue   # already on her feet: nothing to bring along
            res = _partner_act(conn, partner, "stand", sess=sess,
                               in_parley=in_parley)
            if (res.get("ok") and res.get("note") != "already_posed") \
                    or _was_lap:
                _say(out, pc, bind_rules.both_line("stand", mnm, pnm))
        elif ch == "kneel":
            if not (ie.pose_of(pc) or {}).get("on") \
                    and posture_now(conn, pc, now_min) == "kneel":
                if var:
                    _say(out, mid, bind_rules.variant_line(var, mnm, pnm,
                                                           change=ch))
                continue   # already on her knees
            res = _partner_act(conn, partner, "kneel", sess=sess,
                               in_parley=in_parley)
            _say(out, mid, bind_rules.variant_line(var, mnm, pnm, change=ch)
                 if var else bind_rules.both_line("kneel", mnm, pnm))
        elif ch == "lie":
            from db import handshake
            got = handshake.bed_plan(conn, pc, mid, now_min, _locations(),
                                     pair_ok=False)
            # bed_plan answers the bed the MOVER now lies on (he is the
            # anchor there: `mover` in its words is the one who takes the
            # free place — our partner).
            if got.get("ok") and got.get("mover") == pc:
                res = _partner_act(conn, partner, "lie",
                                   target=got["asset"], slot=got["slot"],
                                   sess=sess, in_parley=in_parley,
                                   ground=got.get("floor"))
            if res is None or not res.get("ok"):
                if var == "beside":
                    # Hand in hand abed with no place beside: the mover lies
                    # alone and the hands stay joined (solo).
                    out["effect"] = "solo"
                    out["variant"] = None
                    out["why"] = "no_place"
                    ie.set_pose_variant(mid, None, by=mid)
                    _engaged(out, mid)
                    return out
                if bind_rules.is_intimate(out["nature"]):
                    # An intimate hold never ends on a posture change: the
                    # mover lies, the partner stays, the hold keeps.
                    out["effect"] = "solo"
                    out["variant"] = None
                    out["why"] = "no_room"
                    ie.set_pose_variant(mid, None, by=mid)
                    _engaged(out, mid)
                    return out
                out["why"] = "no_room"
                _say(out, mid, bind_rules.no_room_line(mnm, pnm))
                return _end(conn, out, mover, now_min, player_id=player_id,
                            why="no_room")
            _say(out, mid, bind_rules.variant_line(var, mnm, pnm, change=ch)
                 if var else bind_rules.both_line("lie", mnm, pnm))
        elif ch == "sit":
            if was_on:
                # Off a lap and onto a seat of her own: the lap empties, the
                # host stays where he sits (nothing to bring along).
                ie.set_pose_variant(mid, None, by=mid)
                out["variant"] = None
                out["effect"] = "solo"
                _engaged(out, mid)
                return out
            use = var
            if var == "beside":
                slot = _free_slot_beside(conn, asset, mid, pc, now_min)
                if slot is not False:
                    res = _partner_act(conn, partner, "sit", target=asset,
                                       slot=slot, sess=sess,
                                       in_parley=in_parley)
                    if not res.get("ok"):
                        res = None
                if res is None:
                    if p["verb"] == "kiss":
                        use = "lap_sideways"
                    else:
                        out["effect"] = "solo"
                        out["variant"] = None
                        out["why"] = "no_place"
                        ie.set_pose_variant(mid, None, by=mid)
                        _engaged(out, mid)
                        return out
            if use in bind_rules.LAP_VARIANTS:
                # ON THE SITTER'S LAP: she claims no station. A floor hold
                # keeps the schedule from seating her elsewhere; body_truth
                # reports her `seat`, variant lap_*, on = the sitter.
                try:
                    from db import pose_book
                    room = _locations().get(pc)
                    pose_book.hold_floor(conn, pc, room, "stand", now_min,
                                         src="bracket")
                    pose_book.drop_parley_pose(pc)
                except Exception as exc:
                    print(f"[bind] lap floor hold skipped: {exc}")
                on_map[pc] = mid
            out["variant"] = use
            _say(out, mid, bind_rules.variant_line(use, mnm, pnm, change=ch))
        if res is not None and res.get("ok") and res.get("pose") \
                and res.get("note") != "already_posed":
            out["moved"].append({"cid": pc, "pose": res.get("pose")})
    ie.set_pose_variant(mid, out["variant"], by=mid, on=on_map)
    _engaged(out, mid, on=on_map)
    return out


def _free_slot_beside(conn, asset, mover_cid, partner_cid, now_min):
    """A free place on the mover's furnishing for the partner: the slot
    letter, or False when there is none (a single seat has no place
    beside)."""
    from db import pose_book, posture
    aid = (asset or {}).get("id")
    if not aid:
        return False
    room = _locations().get(mover_cid)
    try:
        occ = pose_book.occupants(conn, room, now_min).get(aid, ())
    except Exception:
        occ = ()
    mine = [s for c, s in occ if c == partner_cid]
    if mine:
        return mine[0]
    taken = {s for c, s in occ}
    slots = [s for s in posture.slots_for(asset.get("name") or "") if s]
    free = [s for s in slots if s not in taken]
    # BESIDE means the NEXT place (bed-council B1.4): on a three-place bench
    # a sitter at one end and a stranger in the middle leave the far end
    # free, which is no place beside her (they "kissed" 1.7 m apart).
    held = [s for c, s in occ if c == mover_cid and s in slots]
    if held and free:
        i = slots.index(held[0])
        free = [s for s in free if abs(slots.index(s) - i) == 1]
    return free[0] if free else False


# ---------------------------------------------------------------------------
# The lanes without a posture verb
# ---------------------------------------------------------------------------

def moved(conn, mover, change, now_min=None, player_id=None, target_cid=None):
    """A body moves without a posture verb: `walk` (approach someone ELSE,
    withdraw, go), `leave` (the room) or `strike` (the striker's own hold).
    Walking up to one's own partner is no change. A coupling broken this way
    rolls nothing. -> the outcome, or None when nothing was held or nothing
    changed."""
    # A PLACEMENT (place()) is a body standing or lying in relation to
    # another, and any step off, any leaving of the room, any blow ends it -
    # held or not, which is why this runs ahead of the hold's own early
    # return. Whoever was placed against a body that left is placed against
    # no one.
    try:
        from db import pose_book
        pose_book.clear_placement(conn, mover["id"])
        if change == "leave":
            pose_book.clear_placements_to(conn, mover["id"])
    except Exception as exc:
        print(f"[bind] placement clear skipped for {mover['id']}: {exc}")
    pose = bound_pose(mover["id"])
    if not pose:
        return None
    # Approaching one's own partner is no change (a walking partner of either
    # store counts: a lord holding hands with one soul and on another's arm
    # may walk up to either).
    _own = set(pose.get("partners") or [])
    try:
        _own |= set(_ie().walking_hold_partners(mover["id"]))
    except Exception:
        pass
    if change == "walk" and target_cid and target_cid in _own:
        return None
    # chip audit 2026-10-12: a WALKING hold's walk rule is solo ("walking is
    # the hold"), so walking up to a THIRD soul left the arm / hand joined
    # while the walker went to someone else. Approaching a third soul ends
    # every walking hold (the stationary holds already end on a walk).
    third = bool(change == "walk" and target_cid and target_cid not in _own)
    now_min = _now(conn, now_min)
    nature = pose.get("nature") or "tender"
    r = bind_rules.rule(pose.get("verb"), change, nature=nature,
                        variant=pose.get("variant"))
    if third and pose.get("verb") in _ie().WALKING_HOLDS \
            and r["effect"] != "blocked":
        r = dict(r, effect="ends", variant=None)
    p = {"pose": pose, "verb": pose.get("verb"), "change": change,
         "effect": r["effect"], "variant": r["variant"], "nature": nature}
    out = _outcome(p, mover["id"])
    res = None
    if r["effect"] == "ends":
        res = _end(conn, out, mover, now_min, player_id=player_id)
    elif r["effect"] == "blocked":
        return out
    # solo (arm-in-arm walking on): the hold IS the walk; nothing to say.
    if third and res is not None:
        # ...and any walking hold left in the OTHER store goes with it.
        try:
            for c, v in list(_ie().walking_holds_of(mover["id"]).items()):
                _release_walking(conn, res, mover, c, v, now_min)
        except Exception as exc:
            print(f"[bind] walking holds end skipped: {exc}")
    return res


def struck(conn, struck_cid, now_min=None):
    """The struck soul's hold breaks too (a strike ends any hold, dealt or
    taken; a coupling broken by a blow rolls nothing). -> end_pose's record
    or None."""
    now_min = _now(conn, now_min)
    # The blow ends the struck soul's placement too (see moved()).
    try:
        from db import pose_book
        pose_book.clear_placement(conn, struck_cid)
    except Exception as exc:
        print(f"[bind] placement clear skipped for {struck_cid}: {exc}")
    try:
        return _ie().end_pose(conn, struck_cid, now_min, reason="struck")
    except Exception:
        return None


def close_couplings(conn, cids, now_min=None, player_id=None, rolled=None,
                    why="parley closed"):
    """The talk (or the scene) closes: every COUPLING any of `cids` is in
    ends as a FINISH — the child roll, once per partner per talk. Tender and
    intimate holds are left as they are. -> [{"partners", "conceived",
    "line"}]."""
    now_min = _now(conn, now_min)
    ie = _ie()
    done = []
    seen = set()
    for c in list(cids or ()):
        if c in seen:
            continue
        e = ie._held_poses.get(c)
        if not e or (e.get("nature") or "tender") != "coupling":
            continue
        # bf1107b P3 (user 11-07: the end of the scene is the souls' own decision): the
        # man's finish/withdraw, chosen by his model and kept on the hold by
        # npc_scene._budget_consent, ends the coupling; absent, it ends as a finish.
        how = e.get("finish") if e.get("finish") in bind_rules.FINISHES else "finish"
        rel = ie.end_pose(conn, c, now_min, reason=why)
        if not rel:
            continue
        seen.update(rel.get("partners") or ())
        got = end_coupling(conn, rel, how, now_min,
                           player_id=player_id, rolled=rolled)
        parts = list(rel.get("partners") or [])
        names = _names(conn, parts[:2])
        line = bind_rules.coupling_end_line(
            how, (names.get(parts[0]) or ("Someone",))[0],
            (names.get(parts[1]) or ("someone",))[0]
            if len(parts) > 1 else "someone")
        print(f"[bind] coupling ends with the {why}: {parts} "
              f"(conceived: {got})")
        done.append({"partners": parts, "conceived": got, "line": line})
    return done


# ---------------------------------------------------------------------------
# face / shift
# ---------------------------------------------------------------------------

def _act_result(line, **extra):
    base = {"ok": True, "refused": False, "narration": None,
            "history_line": line, "bind": None, "deeds": [], "lines": []}
    base.update(extra)
    return base


def _refused(act, narration, key=None):
    return {"ok": False, "refused": True, "act": act,
            "narration": narration, "history_line": None, "bind": None,
            "deeds": [], "lines": [], "refusal": key}


def face(conn, actor, do, target_cid=None, *, now_min=None, player_id=None):
    """THE `face` ACT: turn away from / face toward (`do` = "away" |
    "toward"), a soul (`target_cid`) or, bound and unnamed, the partner.
    Outside a bind it just turns the body. -> {"ok", "refused", "act",
    "narration", "history_line", "facing", "facing_to", "bind" (outcome or
    None), "deeds", "lines"}."""
    from db import pose_book
    cid = actor["id"]
    nm = actor.get("name") or "Someone"
    now_min = _now(conn, now_min)
    if do == "clear":
        room = _locations().get(cid)
        if not pose_book.set_facing(conn, cid, None, room, now_min, to=None,
                                    src="bracket"):
            out = _refused("face", "Nothing comes of it.")
            return {**out, "facing": None, "facing_to": None}
        line = "*You look about you.*"
        out = _act_result(line, act="face", facing=None, facing_to=None,
                          bind=None)
        from db import handshake
        out["deeds"] = [handshake.deed(cid, line, "done")]
        out["lines"] = [line]
        return out
    do = "away" if do == "away" else "toward"
    pose = bound_pose(cid)
    change = "face_away" if do == "away" else "face_toward"
    p = None
    if pose:
        nature = pose.get("nature") or "tender"
        r = bind_rules.rule(pose.get("verb"), change, nature=nature,
                            variant=pose.get("variant"))
        p = {"pose": pose, "verb": pose.get("verb"), "change": change,
             "effect": r["effect"], "variant": r["variant"],
             "nature": nature}
        if r["effect"] == "blocked":
            out = _refused("face", bind_rules.blocked_line(pose.get("verb")))
            return {**out, "facing": None, "facing_to": None}
        if not target_cid:
            target_cid = next(iter(pose.get("partners") or []), None)
    if not pose:
        # Idempotency (2026-10-08): an unbound soul already facing this target
        # must not re-enact the turn afresh every parley turn.
        try:
            cur_facing, cur_to = pose_book.facing_of(_book_rec(conn, cid, now_min))
            if cur_facing == do and cur_to == target_cid and target_cid:
                out = _refused("face", "Already turned that way.")
                return {**out, "facing": None, "facing_to": None}
        except Exception:
            pass
    room = _locations().get(cid)
    if not pose_book.set_facing(conn, cid, do, room, now_min, to=target_cid,
                                src="bracket"):
        out = _refused("face", "Nothing comes of it.")
        return {**out, "facing": None, "facing_to": None}
    tnm = _name_of(conn, target_cid, None) if target_cid else None
    bind = None
    if p is not None:
        bind = _outcome(p, cid)
        if p["effect"] == "ends":
            line = bind_rules.face_line(do, nm, tnm)
            _say(bind, cid, line)
            _end(conn, bind, actor, now_min, player_id=player_id)
        else:
            # A turn ON A LAP keeps the lap (whoever sits on whom still
            # does), and so does one astride.
            keep = (p["variant"] in bind_rules.LAP_VARIANTS
                    or p["variant"] == "astride")
            _on = _lap_map(cid) if keep else None
            _by = (p["pose"].get("variant_by") or cid) if keep else cid
            # A lying shape the turn KEEPS keeps its owner; one it changes
            # (lying <-> spoon, bed-council B2.7) is the turner's (in front).
            if p["variant"] in bind_rules.LYING_VARIANTS \
                    and p["variant"] == p["pose"].get("variant"):
                _by = p["pose"].get("variant_by") or cid
            # A turn that leaves the shape as it was (lying, astride, a lap
            # turn the hold's nature does not allow) moved nothing new.
            _moved = cid
            if p["variant"] and p["variant"] == p["pose"].get("variant") \
                    and (keep or p["variant"] in bind_rules.LYING_VARIANTS):
                _moved = p["pose"].get("moved_by") or cid
            _ie().set_pose_variant(cid, p["variant"], by=_by, on=_on,
                                   moved=_moved)
            line = (bind_rules.variant_line(p["variant"], nm, tnm, change=change)
                    if p["variant"] and p["variant"] != p["pose"].get(
                        "variant") else bind_rules.face_line(do, nm, tnm))
            _say(bind, cid, line)
            _engaged(bind, _by, on=_on, moved_by=_moved)
    else:
        line = bind_rules.face_line(do, nm, tnm)
    out = _act_result(line, act="face", facing=do, facing_to=target_cid,
                      bind=bind)
    if bind is not None:
        out["deeds"] = list(bind["deeds"])
        out["lines"] = list(bind["lines"])
    else:
        from db import handshake
        out["deeds"] = [handshake.deed(cid, line, "done")]
        out["lines"] = [line]
    return out


def _is_lying(rec):
    """Is the body this book record holds LYING? A lie CHOSEN (verb `lie`), or
    a body the server laid on a bed by its schedule (no verb at all: a
    sleeper has none - rule 1c, nobody CHOSE it - so the furniture's own kind
    says `rest`). A sit or a kneel ON a bed is not lying, and a sit or a kneel
    on the bare floor is not lying either: the floor counts only for a lie
    taken there."""
    if not rec:
        return False
    verb = rec.get("verb")
    if verb == "lie":
        return True
    if verb:
        return False
    from db import posture
    return posture.furniture_kind(rec.get("name")) == "rest"


def _lie_together(arec, trec):
    """Do these two bodies lie TOGETHER: both lying, and on the same bed
    (station ids share the part before `:`) or both on the bare floor or
    ground (a lie taken there carries a `ground` noun)."""
    from db import pose_book
    if not (_is_lying(arec) and _is_lying(trec)):
        return False
    abase, _s = pose_book.split_slot(arec.get("station"))
    tbase, _s = pose_book.split_slot(trec.get("station"))
    if abase and tbase:
        return abase == tbase
    return bool(not abase and not tbase and arec.get("ground")
                and trec.get("ground"))


def _unmask(cid):
    """A body that rises is no longer the pose the conversation's in-memory
    maps remember (db/body_truth.live_maps: the player's parley globals, the
    background scene's): drop its stance and acted pose so the book answers.
    Never raises."""
    try:
        import mainref
        M = mainref.live_main()
        for name in ("parley_stances", "parley_poses"):
            d = getattr(M, name, None)
            if isinstance(d, dict):
                d.pop(cid, None)
    except Exception:
        pass
    try:
        import parley_session
        bg = parley_session.background_parley()
        if bg is not None:
            for name in ("stances", "poses"):
                d = getattr(bg, name, None)
                if isinstance(d, dict):
                    d.pop(cid, None)
    except Exception:
        pass


def place(conn, actor, do, target_cid, *, now_min=None, player_id=None):
    """THE `place` ACT - the Pose tab: stand `front` of / `behind` / `beside`
    another body, or, when the two lie together, lie so. The ONE door for the
    player's token and an NPC's act. -> the act-shaped result {"ok",
    "refused", "act", "narration", "history_line", "place", "place_to",
    "place_lying", "facing", "facing_to", "bind", "deeds", "lines"}.

    Refused, before anything is written: no target in the actor's room; the
    target lying while the actor does not lie with them (the Lie-beside offer
    is the consent door into a bed, and a placement never bypasses it); lying
    front/behind where romance is barred (the minor fence - lying beside is
    allowed, they already share the bed or floor). Otherwise: LYING together
    keeps both bodies where they are; STANDING first raises the actor
    (hold_floor, as the parley approach path does) whatever they were doing.
    No feelings move.

    WHILE HELD (a hold and a placement are never both on one body):
      * the hold's context has a shift position of the same name (front /
        behind / beside) with the partner as target: that SHIFT is performed
        instead (shift()'s own result and refusals), `place` and `place_to`
        None, so no placement is ever attached to a held soul;
      * no such position: refused ('held') for a COUPLING (the finish /
        withdraw roll is not bypassed), for an arm hold and a turn of the
        back (lying front), and where the minor fence bars a lying front /
        behind; otherwise the hold ENDS through the one proper end path
        (_end: the let-go lines, claims and follow notes released) and the
        body is then placed, in this one call (`bind` carries the hold's
        end).

    FACING: standing front/behind and lying behind face the target; lying
    front turns the back to them; beside clears the facing (the target's own
    heading)."""
    from db import contact_engine as ce
    from db import handshake, pose_book
    cid = actor["id"]
    nm = actor.get("name") or "Someone"
    now_min = _now(conn, now_min)

    def _no(key):
        out = _refused("place", bind_rules.place_refusal(key), key)
        return {**out, "place": None, "place_to": None, "place_lying": False,
                "facing": None, "facing_to": None}

    do = str(do or "").strip().lower()
    if do not in bind_rules.PLACE_DOS or not target_cid \
            or target_cid == cid:
        return _no("nothing")
    locs = _locations()
    room = locs.get(cid)
    if not room or locs.get(target_cid) != room:
        return _no("not_here")
    pose = bound_pose(cid)
    if pose:
        nature = pose.get("nature") or "tender"
        if target_cid in (pose.get("partners") or []):
            # ON HIS ARM SHE IS ALREADY AT HIS SIDE (bug inbox 20261130-010451,
            # user: "arm in arm is clearly broken"). The model's natural yes to
            # an offered arm is [take, stand, approach, place beside] - and
            # `beside` is no shift of a walking hold, so it fell through to
            # "no counterpart in the hold: end it, then place" and her own
            # placement undid the yes 0.46 s after it landed. Standing beside
            # the one whose arm (or hand) you hold IS the hold: a no-op.
            # Any `do`, not only beside (bugs-1130 live test, W2: Yngvild
            # answered the offered arm with [place front c0] and the hold
            # ended the same way): on a walking hold she cannot stand before
            # or behind him without letting go, and letting go is `let_go`.
            # (Lying together, a `front` on an arm is turning one's back on it:
            # refused below as `held`, place_probe P5a4 - not this no-op.)
            # A real SHIFT of the hold runs first (review Carbon #7: hand in
            # hand lying in bed keeps its spoon / on / under variants).
            mine, theirs = _postures(conn, cid, pose, now_min)
            if do in bind_rules.shift_dos(pose.get("verb"),
                                          pose.get("variant"), mine, theirs,
                                          nature=nature):
                res = shift(conn, actor, do, now_min=now_min)
                return {**res, "place": None, "place_to": None,
                        "place_lying": False, "facing": None,
                        "facing_to": None}
            if pose.get("verb") in _ie().WALKING_HOLDS and not (
                    do == "front" and pose.get("verb") == "arm"
                    and _lie_together(_book_rec(conn, cid, now_min),
                                      _book_rec(conn, target_cid, now_min))):
                out = _act_result(None, act="place", note="already_held")
                return {**out, "place": None, "place_to": None,
                        "place_lying": False, "facing": None,
                        "facing_to": None}
    arec = _book_rec(conn, cid, now_min)
    trec = _book_rec(conn, target_cid, now_min)
    together = _lie_together(arec, trec)
    if _is_lying(trec) and not together:
        return _no("lying_apart")
    barred = False
    if together and do != "beside":
        # THE MINOR FENCE: a body lying close before or behind another is a
        # romantic closeness. Fails CLOSED - a fence that cannot tell does
        # not open.
        try:
            barred = ce.romance_barred(conn, cid, target_cid)
        except Exception as exc:
            print(f"[bind] place minor fence failed closed: {exc}")
            barred = True
    if pose:
        # No counterpart in the hold: end it, then place - unless the hold
        # may not be ended this way (a coupling), or the placement is a
        # turn of the back on an arm, or the minor fence bars it (refused as
        # a held body always was).
        if nature == "coupling" or barred \
                or (pose.get("verb") == "arm" and together
                    and do == "front"):
            return _no("held")
    elif barred:
        out = _refused("place", ce.BARRED_LINE.strip("*"), "minor")
        return {**out, "place": None, "place_to": None,
                "place_lying": False, "facing": None, "facing_to": None}
    ended = None
    if pose:
        ended = _outcome({"pose": pose, "verb": pose.get("verb"),
                          "change": "place", "effect": "ends",
                          "variant": None, "nature": nature}, cid)
        _end(conn, ended, actor, now_min, player_id=player_id, why="place")
        if bound_pose(cid):
            # Nothing was released (the walk led by an unplayed soul): the
            # body is still held, and a held body is not placed.
            return _no("held")
    if not together:
        # STANDING: whatever the actor was doing, they rise (the approach
        # path's own floor hold), and the hold carries the placement. Her
        # acted pose and any mid-scene stance go too, or the body lines say
        # "seated on the bench" over a soul standing at your elbow.
        if not pose_book.hold_floor(conn, cid, room, "stand", now_min,
                                    src="bracket"):
            return _no("nothing")
        _unmask(cid)
    if not pose_book.set_place(conn, cid, do, room, now_min, target_cid,
                               lying=together, src="bracket"):
        return _no("nothing")
    if do == "beside":
        facing = None
    elif together and do == "front":
        facing = "away"
    else:
        facing = "toward"
    pose_book.set_facing(conn, cid, facing, room, now_min,
                         to=target_cid if facing else None, src="bracket")
    tnm = _name_of(conn, target_cid)
    line = bind_rules.place_line(do, together, nm, tnm)
    out = _act_result(line, act="place", place=do, place_to=target_cid,
                      place_lying=together, facing=facing,
                      facing_to=target_cid if facing else None, bind=ended)
    out["deeds"] = list((ended or {}).get("deeds") or []) \
        + [handshake.deed(cid, line, "done")]
    out["lines"] = list((ended or {}).get("lines") or []) + [line]
    return out


def _postures(conn, cid, pose, now_min):
    """(the mover's stance, the first partner's stance) now."""
    partner = next(iter(pose.get("partners") or []), None)
    return (posture_now(conn, cid, now_min),
            posture_now(conn, partner, now_min) if partner else None)


def _first_partner(pose):
    return next(iter((pose or {}).get("partners") or []), None)


# The lying shifts that are a romantic closeness (spoon either way, on,
# under): THE MINOR FENCE (contact_engine.romance_barred) closes them to a
# pair where romance is barred. Lying `beside` is not one.
_LYING_ROMANTIC = ("behind", "front", "on", "under")


def _romance_barred(conn, a, b):
    """contact_engine.romance_barred, failing CLOSED: a fence that cannot tell
    does not open."""
    try:
        from db import contact_engine as ce
        return bool(ce.romance_barred(conn, a, b))
    except Exception as exc:
        print(f"[bind] shift minor fence failed closed: {exc}")
        return True


def shift_context_now(conn, cid, now_min=None):
    """The positional context (bind_rules.shift_context) of `cid`'s hold now,
    or None when nothing is held or no shift is valid."""
    pose = bound_pose(cid)
    if not pose:
        return None
    now_min = _now(conn, now_min)
    mine, theirs = _postures(conn, cid, pose, now_min)
    return bind_rules.shift_context(pose.get("verb"), pose.get("variant"),
                                    mine, theirs)


def shift_options(conn, cid, now_min=None):
    """The `shift` dos valid for `cid`'s hold now ([] = none): the Do
    drawer's options and the grammar's enum — the context's positions, less
    any above the hold's nature (bind_rules.NATURE_MIN), and, where romance
    is barred between the pair, the lying positions that are a closeness."""
    pose = bound_pose(cid)
    if not pose:
        return []
    now_min = _now(conn, now_min)
    mine, theirs = _postures(conn, cid, pose, now_min)
    nature = pose.get("nature") or "tender"
    dos = bind_rules.shift_dos(pose.get("verb"), pose.get("variant"),
                               mine, theirs, nature=nature)
    if dos and bind_rules.shift_context(
            pose.get("verb"), pose.get("variant"), mine,
            theirs) == "lying":
        partner = _first_partner(pose)
        if not partner or _romance_barred(conn, cid, partner):
            dos = [d for d in dos if d not in _LYING_ROMANTIC]
    return dos


def shift(conn, actor, do, *, now_min=None):
    """THE `shift` ACT: a positional variant valid in the hold's context
    (bind_rules.VARIANTS), refused otherwise. The row's `by` says who becomes
    `variant_by` (the body in the shape's role 0: stepping BEHIND someone
    makes THEM the held one); the mover is recorded as `moved_by`. A shape
    above the hold's nature is refused (refusal key `nature`: "Not in this
    embrace."), and so is a lying closeness where romance is barred. -> the
    act-shaped result with `bind`; a refusal carries `refusal`."""
    cid = actor["id"]
    nm = actor.get("name") or "Someone"
    now_min = _now(conn, now_min)
    pose = bound_pose(cid)
    if not pose:
        return _refused("shift", bind_rules.no_shift_line(), "no_shift")
    mine, theirs = _postures(conn, cid, pose, now_min)
    nature = pose.get("nature") or "tender"
    do = str(do or "").strip().lower()
    got = bind_rules.shift(pose.get("verb"), pose.get("variant"), do,
                           mine, theirs, nature=nature)
    if not got.get("ok"):
        print(f"[bind] shift refused: {do!r} in context "
              f"{got.get('context')!r} ({pose.get('verb')}/"
              f"{pose.get('variant')}, {nature}"
              f"{', above the hold' if got.get('why') == 'nature' else ''})")
        if got.get("why") == "nature":
            return _refused("shift", bind_rules.shift_refusal("nature"),
                            "nature")
        return _refused("shift", bind_rules.no_shift_line(), "no_shift")
    var = got["variant"]
    ctx = got["context"]
    partner = _first_partner(pose)
    do_n = bind_rules.SHIFT_ALIASES.get((ctx, do), do)
    if ctx == "lying" and do_n in _LYING_ROMANTIC and (
            not partner or _romance_barred(conn, cid, partner)):
        from db import contact_engine as ce
        return _refused("shift", ce.BARRED_LINE.strip("*"), "minor")
    p = {"pose": pose, "verb": pose.get("verb"), "change": "shift",
         "effect": "solo", "variant": var, "nature": nature}
    bind = _outcome(p, cid)
    pnm = _name_of(conn, partner) if partner else "someone"
    if ctx == "lap":
        _on = _lap_map(cid)
        _by = pose.get("variant_by") or cid
    else:
        _on = None
        _by = partner if (got.get("by") == "partner" and partner) else cid
    _ie().set_pose_variant(cid, var, by=_by, on=_on, moved=cid)
    if var:
        line = bind_rules.variant_line(var, nm, pnm, by_mover=(_by == cid))
    else:
        line = bind_rules.face_line("toward", nm, pnm)
    _say(bind, cid, line)
    _engaged(bind, _by, on=_on, moved_by=cid)
    return _act_result(line, act="shift", bind=bind,
                       deeds=list(bind["deeds"]), lines=list(bind["lines"]))
