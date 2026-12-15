"""FADE TO BLACK — the wiring (Epic B4, user 2026-09-27).

db/fade_scene.py holds the prompt and the one call (the orchestrator's
wording). This module is everything around it, for ONE direction of play: an
intimacy offer (`be_intimate`, `lie_together`) ACCEPTED in a talk with the
player — his offer taken by the NPC (parley_turn's reach settle, read by
main.post_chat_turn after the turn), or the NPC's offer taken by him (the
`take` token in main._execute_player_tokens). A refusal never fades; two
NPCs never fade; the setting `play` never fades.

When it fades:

  1. The passage is asked for (fade_scene.fade_user_prompt + ask_fade, on
     the BACKGROUND slot), names as the PLAYER knows them. No model -> the
     plain line (fade_scene.fade_plain).
  2. The hold ENDS through the one release (handshake.release): a coupling's
     end rolls exactly as the play path does (bind_gate.end_coupling — the
     MAN's choice: the lord's banner pick, or the NPC man's own choice from his
     turn, else finish_rule's keyed answer); an intimate hold ends without a
     roll. Released BEFORE the clock moves, so no tick can take the bind
     away from the roll.
  3. ONE HOUR passes through world_clock.advance (reason "intimacy").
  4. The partner keeps the hour as a memory (memory_gen.write_moment — the
     one memory door), and the shared transcript gets the stage direction
     that an hour passed and how it left them (fade_scene.fade_history_beat).

THE LORD AS THE MAN of a coupling: the ending is his choice, so the scene
does not fade until he makes it — `on_accepted` returns a `choice` banner
instead and remembers the pending hour (`_pending`); `choose` (the
/api/parley/fade endpoint) runs the fade with his pick. Until he picks, the
coupling stands as it would in play (his let-go chip or the talk's close
still end it the play way).

THE be_intimate AFTERMATH (the builder's call, 2026-09-27): the hold ENDS
with the hour, as a coupling's does. The postures stay where they are (a bed
is still lain on), the `after` line places them in words, the rose frame
fades, and any new closeness is a fresh offer. Keeping a tender embrace
instead would leave two bodies rigged in a standing hug for an hour that has
already been told, and keep the rose and the intimate chips live over it.
"""

FADE_VERBS = ("be_intimate", "lie_together")
FADE_MINUTES = 60
# The partner's memory of the hour: above an ordinary talk, below a breaking.
FADE_IMPORTANCE = 8

# PROMPT TEXT / UI COPY — orchestrator owns wording (Epic B4, user 2026-10-07).
HOW_FAR_WITHDRAW = "Only be intimate"
HOW_FAR_WITHDRAW_HINT = "close and tender; no child can come of this"
HOW_FAR_FINISH = "Lie together"
HOW_FAR_FINISH_HINT = "may get a child"

# pid -> {"partner": cid, "stage": "how_far" | "finish" | "asking", "at": abs
# minute (asking only)}
_pending = {}

# nid -> ("withdraw" | "finish", abs minute): the NPC man's OWN choice, set
# from his structured turn (dialogue_actions.execute_structured, the top-level
# `finish` key) in the turn he offered or accepted the deed, consumed by run.
_npc_finish = {}
NPC_FINISH_KEEP_MIN = 180      # an intent older than this lapsed with its scene

# finish_rule's weights: the chance the man WITHDRAWS (keyed, so a replay
# answers the same). Wed to her -> never; otherwise a base lowered by wanting
# an heir and raised by every stake against a child.
WITHDRAW_BASE = 0.25
WITHDRAW_NO_HEIR = -0.15       # childless: an heir is welcome
WITHDRAW_SHE_WED = 0.30        # she is wed elsewhere
WITHDRAW_HE_WED = 0.25         # he is wed elsewhere
WITHDRAW_CHASTE = 0.15
WITHDRAW_PARANOID = 0.15


def mode(m):
    """'fade' | 'play' (main.read_intimacy_setting; fade on any failure)."""
    try:
        got = m.read_intimacy_setting()
    except Exception:
        got = "fade"
    return got if got in ("fade", "play") else "fade"


def _one(conn, q, p=None):
    try:
        r = conn.execute(q, p or {})
        return r.get_next() if r.has_next() else None
    except Exception:
        return None


def _char(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.roles, "
                     "c.gender, c.personality_description", {"id": cid})
    if not row:
        return {"id": cid, "name": "someone", "roles": [], "gender": "",
                "personality": ""}
    return {"id": cid, "name": row[0] or "someone", "roles": list(row[1] or []),
            "gender": row[2] or "", "personality": row[3] or ""}


def _sheet(text, cap=160):
    """One line of a personality description: its first sentence, capped."""
    t = " ".join(str(text or "").split())
    if not t:
        return ""
    for stop in (". ", "! ", "? "):
        i = t.find(stop)
        if 0 < i < cap:
            return t[:i + 1]
    return t if len(t) <= cap else t[:cap].rsplit(" ", 1)[0] + "…"


def _edge(conn, table, a, b):
    try:
        return _one(conn, f"MATCH (p:Character {{id: $a}})-[:{table}]-"
                          f"(q:Character {{id: $b}}) RETURN q.id",
                    {"a": a, "b": b}) is not None
    except Exception:
        return False


def _wed_elsewhere(conn, x, other):
    try:
        r = conn.execute("MATCH (p:Character {id: $x})-[:MARRIED_TO]-"
                         "(s:Character) RETURN s.id", {"x": x})
        while r.has_next():
            if r.get_next()[0] != other:
                return True
    except Exception:
        pass
    return False


def _bond(conn, a, b):
    if _edge(conn, "MARRIED_TO", a, b):
        return "married"
    if _edge(conn, "CONCUBINE_OF", a, b):
        return "concubine"
    if _edge(conn, "IS_LOVER", a, b):
        return "lovers"
    return None


def label_of(m, player_id, cid, name, roles=None):
    """A name as the PLAYER knows it (fog of war)."""
    if cid == player_id:
        return name
    try:
        return m.masked_turn_name(player_id, cid, name, roles) or name
    except Exception:
        return name


def note_npc_finish(nid, finish, now_min):
    """Keep the NPC man's own withdraw|finish for the fade that follows."""
    if nid and finish in ("withdraw", "finish"):
        _npc_finish[nid] = (finish, int(now_min))


def _take_npc_finish(nid, now_min):
    got = _npc_finish.pop(nid, None)
    if got and int(now_min) - got[1] <= NPC_FINISH_KEEP_MIN:
        return got[0]
    return None


def finish_rule(conn, man, woman, now_min):
    """HOW the NPC man's hour ends when he never had a turn to say (the
    lord's two-step how_far pick, an offer settled before his turn, no
    model): 'withdraw' | 'finish', by his nature and his stake, deterministic
    (keyed on the pair and the day). Finish if he is wed to her or wants an
    heir (no child of his own yet); withdraw likelier when she is wed
    elsewhere, he is wed elsewhere, or he is Chaste or Paranoid."""
    from db import drama_engine as de
    if _edge(conn, "MARRIED_TO", man, woman):
        return "finish"
    p = WITHDRAW_BASE
    kids = _one(conn, "MATCH (m:Character {id: $id})-[:IS_PARENT_OF]->"
                      "(c:Character) RETURN c.id", {"id": man})
    if kids is None:
        p += WITHDRAW_NO_HEIR
    if _wed_elsewhere(conn, woman, man):
        p += WITHDRAW_SHE_WED
    if _wed_elsewhere(conn, man, woman):
        p += WITHDRAW_HE_WED
    traits = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
                        "c.visible_traits, c.hidden_traits", {"id": man})
    held = set(((traits[0] if traits else None) or [])
               + ((traits[1] if traits else None) or []))
    if "Chaste" in held:
        p += WITHDRAW_CHASTE
    if "Paranoid" in held:
        p += WITHDRAW_PARANOID
    p = max(0.05, min(0.9, p))
    day = int(now_min) // 1440
    return ("withdraw" if de.h01(f"fadefinish|{man}|{woman}|{day}") < p
            else "finish")


def _held(pid, nid):
    from db import handshake
    p = handshake.shared_bind(pid, nid)
    if not p or (p.get("nature") or "tender") not in ("intimate", "coupling"):
        return None
    return p


def on_accepted(m, conn, ai_client, player, partner_cid, verb, force=False):
    """An intimacy offer between the player and `partner_cid` was just
    ACCEPTED (either direction). -> None when nothing fades (the setting is
    `play`, the verb is not an intimacy verb, or no intimate hold is shared);
    {"choice": banner} when the lord must first choose how a coupling ends
    or how far an intimate hour goes; else the fade's outcome (see `run`).
    `force`: the lord ASKED for the fade (the banner's Lie together, answered
    in her own turn - settle_ask), so it fades under `play` too."""
    from db import contact_engine as ce
    verb = ce.canonical_what(verb)
    if verb not in FADE_VERBS or not player or not partner_cid:
        return None
    if mode(m) != "fade" and not force:
        return None
    pid = player["id"]
    held = _held(pid, partner_cid)
    if not held:
        return None
    nature = held.get("nature") or ""
    if nature == "coupling":
        from db import bind_gate
        if bind_gate.coupling_man(conn, [pid, partner_cid]) == pid:
            _pending[pid] = {"partner": partner_cid, "stage": "finish"}
            other = _char(conn, partner_cid)
            name = label_of(m, pid, partner_cid, other["name"], other["roles"])
            return {"choice": choice_payload(partner_cid, name)}
    elif nature == "intimate":
        ask = ask_how_far(m, conn, pid, partner_cid)
        if ask:
            return ask
    return run(m, conn, ai_client, player, partner_cid)


def ask_how_far(m, conn, pid, partner_cid):
    """The 'how far does it go?' banner for an intimate hour, remembered as
    pending -> {"choice": banner}; None when there is no question to ask: two
    of one sex have be_intimate as their full act (bf1107c M1, user 11-07),
    and offering them 'Lie together' only for handshake to refuse it faded
    a plain hour under a pick the player never got. Shared by the setting's
    fade (on_accepted) and the play-it-out button (/api/parley/fade_now)."""
    from db import handshake
    if not handshake.opposite_sex(conn, pid, partner_cid):
        return None
    _pending[pid] = {"partner": partner_cid, "stage": "how_far"}
    other = _char(conn, partner_cid)
    name = label_of(m, pid, partner_cid, other["name"], other["roles"])
    return {"choice": how_far_payload(partner_cid, name)}


def how_far_payload(partner_cid, partner_name):
    return {"partner_cid": partner_cid, "partner_name": partner_name,
            "text": f"The hour with {partner_name} is yours. How far does it go?",
            "withdraw": HOW_FAR_WITHDRAW,
            "withdraw_hint": HOW_FAR_WITHDRAW_HINT,
            "finish": HOW_FAR_FINISH,
            "finish_hint": HOW_FAR_FINISH_HINT,
            "stage": "how_far"}


def choice_payload(partner_cid, partner_name):
    from db import fade_scene
    copy = fade_scene.fade_banner_copy(partner_name)
    return {"partner_cid": partner_cid, "partner_name": partner_name,
            **copy, "stage": "finish"}


def pending_choice(pid):
    return dict(_pending.get(pid) or {}) or None


def choose(m, conn, ai_client, player, finish):
    """The lord's banner pick (`finish`: withdraw | finish) for the coupling
    or intimate hour waiting on it. -> the fade's outcome, a chained
    {"choice": choice_payload(...)} banner, or None when nothing waits (the
    hold ended some other way meanwhile)."""
    pid = player["id"]
    pend = _pending.pop(pid, None)
    if not pend:
        return None
    nid = pend.get("partner")
    stage = pend.get("stage") or "finish"

    if stage == "finish":
        held = _held(pid, nid)
        if not held or (held.get("nature") or "") != "coupling":
            print(f"[fade] the pick came too late: no coupling with {nid}")
            return None
        how = "withdraw" if finish == "withdraw" else "finish"
        return run(m, conn, ai_client, player, nid, finish=how)

    if stage == "how_far":
        held = _held(pid, nid)
        if not held or (held.get("nature") or "") != "intimate":
            print(f"[fade] the pick came too late: no intimate hold with {nid}")
            return None

        if finish == "withdraw":
            return run(m, conn, ai_client, player, nid)

        # "finish" -> Lie together: the partner answers in HER OWN turn (user
        # 11-08), like any offer in a talk - never by a regard roll that does
        # not hear the talk. The client sends the ordinary lie_together offer
        # token; post_chat_turn settles the pending through settle_ask.
        from db import drama_engine as de
        other = _char(conn, nid)
        name = label_of(m, pid, nid, other["name"], other["roles"])
        _pending[pid] = {"partner": nid, "stage": "asking",
                         "at": de.now_abs(conn)}
        return {"ask": {"what": "lie_together", "target_cid": nid,
                        "partner_name": name}}

    return None


ASK_STALE_MIN = 30      # an unanswered ask older than this is dropped


def asking_for(pid, partner_cid=None):
    """The pending 'asking' record (Lie together put to her, her turn not yet
    heard) for `pid` [and `partner_cid`], or None."""
    p = _pending.get(pid)
    if not p or p.get("stage") != "asking":
        return None
    if partner_cid is not None and p.get("partner") != partner_cid:
        return None
    return dict(p)


def settle_ask(m, conn, ai_client, player, target_cid, verb, outcome):
    """HER ANSWER to the banner's Lie together, heard in her own turn
    (post_chat_turn, after the reply). Pops the pending. `outcome` 'accepted'
    -> the fade as the accepted offer gives it (a coupling; the lord as the
    man picks Withdraw/Finish), forced so it fades under `play` too; anything
    else (refused, or her turn never answered) -> an intimate hour faded with
    declined=True. A pending for another partner, another verb, or older
    than ASK_STALE_MIN game minutes is dropped, never acted on (None)."""
    from db import contact_engine as ce
    from db import drama_engine as de
    pid = player["id"]
    pend = _pending.get(pid)
    if not pend or pend.get("stage") != "asking":
        return None
    _pending.pop(pid, None)
    nid = pend.get("partner")
    age = de.now_abs(conn) - int(pend.get("at") or 0)
    if (target_cid != nid or ce.canonical_what(verb) != "lie_together"
            or age > ASK_STALE_MIN or age < 0):
        print(f"[fade] ask of {nid} dropped (turn for {target_cid}/{verb}, "
              f"{age} min old)")
        return None
    if outcome == "accepted":
        return on_accepted(m, conn, ai_client, player, nid, "lie_together",
                           force=True)
    return run(m, conn, ai_client, player, nid, declined=True)


def _where_after(conn, pair):
    """'Both lie on the bed.' / 'A sits on the bench; B stands.' -- where the
    two bodies are when the hour ends, from the pose book (the postures stay
    through the fade, 09-27). '' when unread."""
    try:
        from db import pose_book, drama_engine as de
        now = de.now_abs(conn)
        how = []
        for cid, name in pair:
            rec = pose_book.peek(conn, cid, now) or {}
            v = str(rec.get("verb") or "")
            if not v and rec.get("station"):
                # a schedule / assigned booking carries no verb: its
                # furnishing says it (handshake's seatedOrLying reading)
                from db import posture as _po_w
                v = {"rest": "lie", "seat": "sit"}.get(
                    _po_w.furniture_kind(rec.get("name")), "")
            f = str(rec.get("name") or "").strip().lower()
            st = ("lie" if v in ("lie", "rest", "sleep") else
                  "sit" if v in ("sit", "seat") else
                  "kneel" if v == "kneel" else "stand")
            on = f" on the {f}" if f and st != "stand" else ""
            how.append((name, st, on))
        if len(how) == 2 and how[0][1:] == how[1][1:]:
            verb, on = how[0][1], how[0][2]
            return f"Both still {verb}{on}." if verb != "stand" else "Both stand."
        words = {"lie": "lies", "sit": "sits", "kneel": "kneels", "stand": "stands"}
        return " ".join(f"{n} {words[v]}{on}." for n, v, on in how)
    except Exception:
        return ""


def run(m, conn, ai_client, player, partner_cid, finish=None, declined=False):
    """THE FADE. -> {"fade": {passage, after, minutes, nature, finish,
    plain}, "pose_broken": wire block or None, "world": the hour's
    world_clock snapshot or None, "conceived": mother's cid or None}."""
    import world_clock
    import scene_context
    from db import drama_engine as de
    from db import fade_scene
    from db import handshake
    from db import bind_gate
    from db import memory_gen

    pid = player["id"]
    held = _held(pid, partner_cid)
    if not held:
        return None
    nature = held.get("nature") or "intimate"
    me = _char(conn, pid)
    other = _char(conn, partner_cid)
    a_name = player.get("name") or me["name"]
    b_name = label_of(m, pid, partner_cid, other["name"], other["roles"])
    man = (bind_gate.coupling_man(conn, [pid, partner_cid])
           if nature == "coupling" else None)

    # --- how it ends for the man: DECIDED here, before the narrator is asked
    # (the narrator is told, it no longer decides). The lord's pick; or the
    # NPC man's own choice from his turn; or the keyed rule.
    how = None
    if nature == "coupling" and man is not None:
        if man == pid:
            how = finish if finish in ("withdraw", "finish") else "finish"
        else:
            now_f = de.now_abs(conn)
            how = (_take_npc_finish(man, now_f)
                   or finish_rule(conn, man, pid, now_f))

    # --- the passage -------------------------------------------------------
    # The talk before the hour, BEFORE this run appends its own beat; her real
    # name masked as the player knows her (fog of war).
    talk = []
    try:
        import re as _re
        real = other["name"]
        # Her full name, then each part of it (a first name alone in a line),
        # whole words only (Argon 11-08: a plain replace missed "Edith").
        _parts = []
        if real and real != b_name:
            _parts = [real] + [w for w in real.split()
                               if len(w) >= 3 and w not in b_name]
        _pat = (_re.compile(r"\b(?:" + "|".join(_re.escape(p) for p in _parts)
                            + r")\b") if _parts else None)
        # THE PAIR'S OWN TALK (user 11-08 "nothing really happened": the
        # room's last 20 lines were a steward's quarrel over the render, the
        # partner had four of them). A line spoken by another soul in the
        # room, or a stage line naming neither of the two, is not theirs.
        # The lord may speak under any label ("Lord", a title), so a
        # speaker is dropped only when he is a known third soul.
        _others = set()
        try:
            for _n in (m.fetch_characters(conn)[1] or []):
                if _n.get("id") not in (pid, partner_cid) and _n.get("name"):
                    _others.add(str(_n["name"]))
        except Exception:
            _others = set()
        _pair_words = [w for w in {real, b_name, a_name, me["name"]} if w]
        for _ln in list(getattr(m, "session_history", None) or [])[-80:]:
            _sp = str((_ln[0] if len(_ln) > 0 else "") or "")
            _tx = str((_ln[1] if len(_ln) > 1 else "") or "")
            if _sp in _others:
                continue
            if _sp in ("", "Narrator") and not any(w in _tx
                                                   for w in _pair_words):
                continue
            if _pat is not None:
                _sp, _tx = _pat.sub(b_name, _sp), _pat.sub(b_name, _tx)
            talk.append((_sp, _tx))
        talk = talk[-20:]
        print(f"[fade] the narrator is given {len(talk)} lines of the "
              f"pair's talk")
    except Exception as exc:
        print(f"[fade] talk block skipped: {exc}")
        talk = []
    got = None
    try:
        now0 = de.now_abs(conn)
        hour = scene_context.time_phase(now0 % 1440, de.date_of_abs(now0))
        room_id = (getattr(m, "character_locations", None) or {}).get(pid)
        room_row = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.name",
                        {"r": room_id}) if room_id else None
        room_name = (room_row[0] if room_row else None) or "a private room"
        # What the room holds (bug 11-15: the narrator, told only the room's
        # name, led them "away from the bed" in a parlour with none). The
        # room's AssetPoints, deduped as scene_context does; None when the
        # room is unknown, so no fact is told rather than a false one.
        furnishings = None
        if room_row:
            f_row = _one(conn,
                         "MATCH (:LocationNode {id: $r})-[:CONTAINS]->"
                         "(a:LocationNode) WHERE a.type = 'AssetPoint' "
                         "AND a.name IS NOT NULL RETURN collect(a.name)",
                         {"r": room_id})
            if f_row is not None:   # a failed query tells nothing
                furnishings, _seen_f = [], set()
                for _f in (f_row[0] or []):
                    _fn = str(_f or "").strip().lower()
                    if _fn and _fn not in _seen_f:
                        _seen_f.add(_fn)
                        furnishings.append(_fn)
        bond_line = fade_scene.fade_bond_line(
            _bond(conn, pid, partner_cid), a_name, b_name,
            _wed_elsewhere(conn, pid, partner_cid),
            _wed_elsewhere(conn, partner_cid, pid))
        prompt = fade_scene.fade_user_prompt(
            {"name": a_name, "gender": me["gender"]},
            {"name": b_name, "gender": other["gender"]},
            nature=nature, room_name=room_name, hour_phrase=hour,
            bond_line=bond_line, a_sheet=_sheet(me["personality"]),
            b_sheet=_sheet(other["personality"]),
            finish_man=(b_name if man == partner_cid else
                        a_name if man == pid else None),
            finish_decided=how,
            declined_by=(b_name if declined else None), talk=talk,
            furnishings=furnishings,
            where_after=_where_after(conn, [(pid, a_name), (partner_cid, b_name)]))
        got = fade_scene.ask_fade(ai_client, prompt,
                                  id_slot=getattr(m, "BACKGROUND_SLOT_ID",
                                                  None))
    except Exception as exc:
        print(f"[fade] passage call skipped: {exc}")
        got = None
    plain = got is None
    if plain:
        got = fade_scene.fade_plain(a_name, b_name, nature)

    # --- the end of the hold (the one release; the roll lives there) -------
    ender = man or pid
    rel = None
    try:
        rel = handshake.release(
            conn, ender, de.now_abs(conn), player_id=pid, finish=how,
            rolled=getattr(m, "bed_rolled_with", None))
    except Exception as exc:
        print(f"[fade] release skipped: {exc}")
    # --- the hour ----------------------------------------------------------
    world = None
    try:
        world = world_clock.advance(
            conn, FADE_MINUTES, reason="intimacy", dispatch_idle=False,
            lanes_timeout_s=world_clock.PUMP_WAIT["talk"])
    except Exception as exc:
        print(f"[fade] the hour did not pass: {exc}")

    # The hour is spent and the hold is over: an NPC it left bare dresses
    # again (the third door db/dressing.py names, beside release_pair_holds
    # and parley close) - else the passage says she dressed while her body
    # stays bare in the room (bug 20261120-230236). A soul the rota has
    # asleep stays as she is.
    # Unlike redress_if_bare, a partner left in her smallclothes dresses too:
    # whatever she took off (`last`) comes back on. The player is never
    # dressed here (he acts by chips only).
    try:
        from db import dressing as _dr_fade, outfit_store as _os_fade
        from db import verb_law as _vl_fade
        _locs_fade = getattr(m, "character_locations", None)
        _n_dr = 0
        for _c in dict.fromkeys(list((rel or {}).get("partners") or [])
                                + [partner_cid]):
            if not _c or _c == pid:
                continue
            _rec = _os_fade.load_outfit(conn, _c) or {}
            if not _rec.get("last"):
                continue
            if _vl_fade._asleep(conn, _c, de.now_abs(conn)):
                continue
            if _dr_fade.redress(conn, _c, locations=_locs_fade).get("ok"):
                _n_dr += 1
        if _n_dr:
            print(f"[fade] {_n_dr} dressed again after the hour")
    except Exception as exc:
        print(f"[fade] redress skipped: {exc}")

    # The bodies AFTER the hour: _end_floor stands an unbooked partner at the
    # post-fade clock, so a short hold cannot lapse inside the hour and let
    # the schedule re-seat her.
    pose_broken = None
    if rel:
        from db import body_truth
        pose_broken = body_truth.broken_dict(
            conn, {"verb": rel.get("verb"), "finish": rel.get("finish")},
            "faded", rel.get("nature") or nature,
            partners=list(rel.get("partners") or []))

    # --- the partner's memory, the transcript's beat ------------------------
    now1 = de.now_abs(conn)
    passage, after = got.get("passage") or "", got.get("after") or ""
    memory_gen.write_moment(
        conn, partner_cid, passage, FADE_IMPORTANCE, now1, about_id=pid,
        narrative=(f"{passage} {after}".strip() if after else None))
    beat = fade_scene.fade_history_beat(after)
    try:
        m.session_history.append(("Narrator", beat))
    except Exception as exc:
        print(f"[fade] history beat skipped: {exc}")
    try:
        wh = m.witnessed_history
        members = set(getattr(m, "active_parley_members", None) or ()) \
            | {partner_cid}
        for c in members:
            if c and c != pid:
                wh.setdefault(c, []).append(("Narrator", beat))
    except Exception as exc:
        print(f"[fade] witnessed beat skipped: {exc}")
    if declined:
        print(f"[fade] {partner_cid} would not lie together; an intimate "
              f"hour faded instead")
    print(f"[fade] {nature} hour with {partner_cid} faded "
          f"({'plain' if plain else 'passage'}; finish={how}; "
          f"conceived={(rel or {}).get('conceived')})")
    return {"fade": {"passage": passage, "after": after,
                     "minutes": FADE_MINUTES, "nature": nature,
                     "finish": how, "plain": plain,
                     "partner_cid": partner_cid,
                     **({"declined": "lie_together"} if declined else {})},
            "pose_broken": pose_broken, "world": world,
            "conceived": (rel or {}).get("conceived")}
