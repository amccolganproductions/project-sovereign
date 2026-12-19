"""
council_absent.py - THE COUNCIL SITS WITHOUT YOU (bug inbox 10-21, plan D1/D4).

WHAT WAS WRONG
--------------
A lord who excused himself from his council left it to a background TALK
(npc_scene, tone 'talk' - "a passing talk in a room, not a council"): four of
the table bantered, no question was ever put, and at the rising a coin-flip
table (council_session.run_absent_table) CARRIED his tabled business and
ENACTED it on the spot - money spent, works begun - with no model anywhere.
Said plainly: "If they are just chatting generally, there's no point. I want
them to be proactive! ... they make a decision, but present it to me to be
approved."

WHAT THIS IS
------------
The table's own driver. While a council sitting is live and the lord is not
at the board (excused - in the hall or gone - or walked out), each idle pump
gives it ONE step, and each step is at most ONE model beat on the background
slot, through idle_engine's own pipeline (prepare on the request thread with
the connection, the model call alone on the background thread, commit on a
later pump on the request thread). Per agenda item:

  1. pick    the next item: the question left on the floor, else the lord's
             agenda (on-floor first, never one already advised on and still
             pending, never one this sitting settled), else the dawn's own
             structured matter. matters.ABSENT_ITEMS_PER_SITTING caps it.
  2. put     the chair phrases the question (council_division.propose_motion,
             the in-person chair's own prompt); parley_session.put_motion.
  3. debate  2-4 lines from the seated (weighted to those with a stake),
             each written by the scene line builder (parley_turn's turn, the
             FORMAL council prompt, sess.scene_tone 'council').
  4. divide  each voter polled separately (poll_head / poll_one - the
             in-person division's prompt, the shared head prefilled once on
             the background slot; the item holds the slot from the put to the
             count, so no league job evicts that prefix mid-division), the
             stake reader over each vote, the count (council_division.count).
  5. record  NOTHING IS ENACTED. The verdict, the votes and the reasons are a
             RECOMMENDATION in db/council_recs (the docket overlays it on the
             matter's card: Seal it / Refuse / Overrule / Let it stand), and
             the question leaves the floor as advice
             (parley_session.advise_motion).

THE MECHANICAL FALLBACK (same recs, `by: "mechanical"`): no voice
(`ai_client` is None, or SOVEREIGN_NO_LLM), the model failing LLM_FAIL_LIMIT
times in one sitting, or the clock jumping past the sitting's hour with items
untaken (`catch_up`, run by main._rise_the_sitting before an absent rising):
the item is put in the agenda's own words, there is no debate, and each vote
is the stake reader's else the keyed die (the same two the old absent table
used, so a replay lands the same way).

THE CURSOR lives on the formal register (parley_session.absent_cursor), plain
JSON, saved and restored with it (save/reload mid-sitting resumes where it
stood). The beat in flight is module memory: a reload simply re-asks it.

THE LETTER: `letter_facts` gathers what the chair would write; `write_letter`
is the orchestrator's to fill (the prompt is not written here) and returns
None until it is.
"""
import os
import time
import traceback

from db import drama_engine as de

# How many debate lines an item is argued for before the hands go up: two, and
# one more for each councillor with a stake in it, at most four.
DEBATE_LINES_MIN = 2
DEBATE_LINES_MAX = 4
# The driver's own transcript (the cursor's `lines`): the window the chair's
# question, the debate and the poll's head read, and what a rejoining lord
# finds carried into his talk. Bounded, so the saved register stays small.
TRANSCRIPT_KEEP = 18
LINE_MAX = 600
# A beat whose thread has not answered in this long is a corpse: it is
# dropped and the step is taken mechanically (the slot claim itself is broken
# by idle_engine after LLM_INFLIGHT_MAX_S).
JOB_MAX_S = 120.0
# This many failed model beats in one sitting and the rest of it is taken
# mechanically: a voice that is down must not hold the table for an hour.
LLM_FAIL_LIMIT = 3
# The die's lean for a councillor with no stake (the old absent table's 0.65).
DIE_FOR = 0.65
# A probe with a stub client under SOVEREIGN_NO_LLM sets this to drive the
# model path; a real no-LLM run leaves it False and is mechanical.
TRUST_CLIENT = False

_job = None                 # the one beat in flight (module memory, by design)
_sheets = {"key": None, "by_id": {}}     # the poll's full sheets, per item
_heads = {}                 # (item key, div_n) -> the poll's shared head


def _ps():
    import parley_session
    return parley_session


def _ie():
    from db import idle_engine
    return idle_engine


def _main():
    try:
        import mainref
        m = mainref.live_main()
    except Exception:
        m = None
    return m if (m is not None and hasattr(m, "fetch_characters")) else None


def _one(conn, q, p=None):
    try:
        res = conn.execute(q, p or {})
        return res.get_next() if res.has_next() else None
    except Exception:
        return None


def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id")
    return row[0] if row else None


def _names(conn, cids):
    out = {}
    ids = [c for c in cids if c]
    if not ids:
        return out
    try:
        res = conn.execute("MATCH (c:Character) WHERE c.id IN $ids "
                           "RETURN c.id, c.name", {"ids": ids})
        while res.has_next():
            cid, nm = res.get_next()
            out[cid] = nm or "someone"
    except Exception:
        pass
    return out


def _spec(item):
    out = {"kind": item.get("kind", ""), "args": dict(item.get("args") or {})}
    if item.get("fiscal_key"):
        out["fiscal_key"] = item["fiscal_key"]
    return out


def _cap():
    try:
        from db import matters
        return int(matters.ABSENT_ITEMS_PER_SITTING)
    except Exception:
        return 4


def _mechanical(ai_client, cur):
    if ai_client is None or (cur or {}).get("mech"):
        return True
    return os.environ.get("SOVEREIGN_NO_LLM") == "1" and not TRUST_CLIENT


# --------------------------------------------------------------- the cursor

def _fresh_cursor(cur, now_min):
    cur.clear()
    cur.update({"v": 1, "stage": "pick", "n": 0, "taken": [], "item": None,
                "lines": [], "seq": 0, "carried_seq": 0, "recs": [],
                "fails": 0, "mech": False, "yield": False, "pruned": False,
                "spoke_count": {},
                "started_abs": int(now_min) if now_min is not None else 0})


def _valid(cur):
    """A restored cursor is read defensively: a damaged one starts over."""
    try:
        return (cur.get("v") == 1
                and cur.get("stage") in ("pick", "put", "debate", "divide", "done")
                and isinstance(cur.get("taken"), list)
                and isinstance(cur.get("lines"), list)
                and isinstance(cur.get("recs"), list)
                and (cur.get("item") is None or isinstance(cur.get("item"), dict)))
    except Exception:
        return False


def _cursor(now_min=None, seed=None):
    """The live cursor (created on a live council register), or None."""
    cur = _ps().absent_cursor(create=True)
    if cur is None:
        return None
    if not _valid(cur):
        _fresh_cursor(cur, now_min)
        if seed is None:
            seed = _lord_room_lines()
        for spk, text in seed or ():
            _add_line(cur, spk, text)
        # what was seeded is already in the lord's own transcript
        cur["carried_seq"] = cur["seq"]
    return cur


def _lord_room_lines():
    """The sitting's talk so far, for a cursor born without one (the lord
    walked out of the hall rather than taking his leave): the lord's own
    transcript, unless he is already in a talk of his own elsewhere."""
    m = _main()
    if m is None:
        return []
    try:
        if set(getattr(m, "active_parley_members", None) or ()):
            return []
        return list(getattr(m, "session_history", None) or [])[-12:]
    except Exception:
        return []


def begin(conn, history_lines=None, now_min=None):
    """The lord has excused himself (main.post_parley_leave): the table goes on
    with its own transcript, seeded from the sitting's talk. Idempotent."""
    if not _ps().formal_is_council():
        return None
    if now_min is None:
        try:
            now_min = de.now_abs(conn)
        except Exception:
            now_min = 0
    cur = _ps().absent_cursor(create=True)
    if cur is None:
        return None
    if not _valid(cur):
        _cursor(now_min, seed=list(history_lines or [])[-12:])
    return cur


def _add_line(cur, speaker, text, cid="", at=None):
    try:
        from db import when as _when
        if at is None:
            at = _when.stamp_of(text)
        if not cid:
            cid = _when.speaker_id_of(text) or ""
    except Exception:
        pass
    if at is None:
        try:
            from db import when as _when2
            at = _when2.current_abs()
        except Exception:
            at = None
    cur["seq"] = int(cur.get("seq") or 0) + 1
    cur["lines"].append([str(speaker or ""), str(text or "")[:LINE_MAX],
                         None if at is None else int(at), str(cid or ""),
                         cur["seq"]])
    del cur["lines"][:-TRANSCRIPT_KEEP]


def _history(cur):
    """The driver's transcript as the prompt builders read one."""
    from db import when as _when
    out = _when.Transcript()
    for row in cur.get("lines") or ():
        try:
            spk, text, at = row[0], row[1], row[2]
            cid = row[3] if len(row) > 3 else None
            out.extend([(spk, _when.Said(text, at, speaker_id=cid or None))])
        except Exception:
            continue
    return out


def transcript():
    """[{speaker, text, cid, at}] of the absent sitting's talk - what a
    listener at the door hears (plan D6) - or []."""
    cur = _ps().absent_cursor()
    if not cur or not _valid(cur):
        return []
    return [{"speaker": r[0], "text": r[1], "at": r[2],
             "cid": (r[3] if len(r) > 3 else "")} for r in cur["lines"]]


def agenda_done():
    """Has the absent table run out of business (or reach)? The rising reads
    it: a table with nothing left to decide rises, it does not chat."""
    cur = _ps().absent_cursor()
    return bool(cur) and _valid(cur) and cur.get("stage") == "done"


def sitting_recs():
    """The rec keys this sitting filed (read before the register closes)."""
    cur = _ps().absent_cursor()
    if not cur or not _valid(cur):
        return []
    return list(cur.get("recs") or [])


# ------------------------------------------------------------ the bubbles

def _say(conn, cur, name, cid, text, player_id=None, locations=None):
    """One line of the sitting: into the driver's transcript, and - when the
    lord stands in the hall watching - over its speaker's head."""
    _add_line(cur, name, text, cid=cid)
    try:
        ps = _ps()
        m = _main()
        locs = locations if locations is not None else (
            getattr(m, "character_locations", None) if m else None) or {}
        pid = player_id or _player_id(conn)
        room = ps.formal_room()
        if cid and pid and room and locs.get(pid) == room:
            shown = name
            try:
                shown = _ie()._seeker_shown_name(conn, cid, name, pid)
            except Exception:
                pass
            from db import npc_scene
            npc_scene.show_line("council", cid, shown, text)
    except Exception as exc:
        print(f"[council] a line was not shown: {exc}")


# ------------------------------------------------------------ the context

def _ctx(conn, player_id=None):
    """What a live sitting's step needs from the register and the graph."""
    ps = _ps()
    st = ps.formal_state()
    seated = sorted(st.get("seated") or ())
    chair = st.get("chair_id") or (seated[0] if seated else None)
    pid = player_id or _player_id(conn)
    tid = ""
    if pid:
        try:
            from db import matters
            tid = matters.council_title_id(conn, pid)
        except Exception as exc:
            print(f"[council] the absent table's title was not read: {exc}")
    baked = None
    try:
        from db import council_session as cs
        bk = cs.baked_matter(conn, st.get("ev_id") or "")
        baked = ({"spec": bk["spec"], "line": bk["line"],
                  "matter_id": bk.get("matter_id") or ""} if bk["found"]
                 else {"spec": ps.formal_matter_spec(),
                       "line": st.get("matter_line") or "",
                       "matter_id": ps.formal_matter_id()})
        # bug 20261120-222930 / 221621: a baked matter that was answered by another
        # motion, ended, or put off by a defer is not weighed by the absent table
        from db import matters as _mt_abs
        if bk["found"] and _mt_abs.sitting_matter_skipped(conn, ps, bk,
                                                          title_id=tid or None):
            baked["spec"] = None
    except Exception as exc:
        print(f"[council] the dawn's matter was not read: {exc}")
    return {"ev_id": st.get("ev_id") or "", "seated": seated, "chair": chair,
            "pid": pid, "tid": tid, "baked": baked, "live": True,
            "settled": ps.spec_settled}


def _rec_pending(conn, tid, key):
    try:
        from db import council_recs
        r = council_recs.get(conn, tid, key)
        return bool(r) and r.get("status") == "pending"
    except Exception as exc:
        print(f"[council] the recommendations were not read: {exc}")
        return False


def _make_item(matter_id, spec, line, key):
    return {"matter_id": matter_id or "", "key": key, "kind": spec["kind"],
            "args": dict(spec.get("args") or {}),
            "fiscal_key": spec.get("fiscal_key", "") or "",
            "line": line or "", "motion": "", "mover": "", "stake": {},
            "debate_left": 0, "spoke": [], "div_n": None, "voters": [],
            "votes": {}, "reasons": {}, "llm": False}


def _next_item(conn, cur, ctx):
    """The table's next business, or None (see the module docstring, 1)."""
    from db import matters
    tid, pid = ctx["tid"], ctx["pid"]
    if not tid:
        return None
    if not cur.get("pruned"):
        # what another window settled leaves the agenda BEFORE the table reads it
        try:
            matters.prune_agenda(conn, pid)
        except Exception as exc:
            print(f"[council] the agenda was not pruned: {exc}")
        cur["pruned"] = True
    taken = set(cur.get("taken") or ())
    blobs = {}
    try:
        from db import council_session as cs
        blobs = cs.fiscal_blobs(conn, tid)
    except Exception:
        blobs = {}
    ag = matters.agenda(conn, tid)
    ordered = ([x for x in ag if x.get("on_floor")]
               + [x for x in ag if not x.get("on_floor")])
    riding = matters._riding_ids(conn)     # his answer rides in a letter (db/matter_post.py)
    # bugs-1121 review (Neon #4): what the lord set aside, or what the sitting
    # already settled by identity, is not weighed behind his back either
    try:
        dmap, today_abs = matters.deferred_map(conn), matters._today(conn)
    except Exception:
        dmap, today_abs = {}, 0
    ps_ni = _ps()
    for it in ordered:
        spec = matters.motion_of(it, tid)
        if not spec.get("kind"):
            continue
        imid = str(it.get("matter_id") or "")
        if imid and (int(dmap.get(imid, 0) or 0) > today_abs or ps_ni.matter_settled(imid)):
            continue
        key = matters.motion_key(spec["kind"], spec["args"])
        if it.get("matter_id") in taken or key in taken or it.get("matter_id") in riding:
            continue
        if ctx["settled"](spec) or _rec_pending(conn, tid, key):
            continue
        return _make_item(it.get("matter_id"), spec,
                          matters.item_line(conn, it, blobs), key)
    # THE DAWN'S OWN MATTER, when it is structured and nobody tabled it: the
    # table weighs it too - as advice, like everything else it does without
    # him (the old table only "leaned" on it; now nothing is enacted at all,
    # so it may divide on it). The county's free trouble has nothing to seal.
    bk = ctx.get("baked") or {}
    spec = bk.get("spec")
    if spec and spec.get("kind") and not ctx["settled"](spec) \
            and not any(matters._same_motion(x, spec) for x in ag):
        key = matters.motion_key(spec["kind"], spec.get("args"))
        fk = spec.get("fiscal_key") or ""
        mid = (str(bk.get("matter_id") or "").strip()
               or (f"fiscal:{tid}:{fk}" if fk
                   else matters.matter_id_for(spec["kind"], spec.get("args"))))
        if key not in taken and mid not in taken and not _rec_pending(conn, tid, key):
            line = bk.get("line") or ""
            if not line:
                try:
                    eff_fn = getattr(matters, "effect_summary", None)
                    if callable(eff_fn):
                        line = str(eff_fn(conn, spec) or "").strip()
                except Exception:
                    line = ""
            if not line:
                line = str(getattr(matters, "strategic_proposal_line", lambda _s: "")(spec) or "").strip()
            if not line:
                try:
                    from db import finance_matters as fmat
                    line = fmat.proposal_line(spec, blobs)
                except Exception:
                    line = ""
            return _make_item(mid, dict(spec), line, key)
    return None


def has_structured_business(conn, pid, title_id, baked_spec=None):
    if isinstance(baked_spec, dict) and baked_spec.get("kind"): return True
    if not (pid and title_id): return False
    try:
        from db import matters
        dmap, today_abs, riding = matters.deferred_map(conn), matters._today(conn), matters._riding_ids(conn)
        return any((spec := matters.motion_of(it, title_id)).get("kind") and not ((mid := str(it.get("matter_id") or "")) and (int(dmap.get(mid, 0) or 0) > today_abs or mid in riding)) and not _rec_pending(conn, title_id, matters.motion_key(spec["kind"], spec["args"])) for it in matters.agenda(conn, title_id))
    except Exception: return False


def _settle_counted_pending(conn, cur, ctx):
    """If the lord stepped out while a Step 4 division waited on ratification
    (PHASE_COUNTED_PENDING), never stall and never enact behind his back: file
    the already-counted verdict as a pending recommendation in `council_recs`
    (for structured specs) and clear the pending floor as advice so the absent
    council moves cleanly to the next agenda item."""
    ps = _ps()
    cp = ps.formal_counted_pending()
    if not cp:
        ps.set_phase(ps.PHASE_BETWEEN_MATTERS)
        cur["item"] = None
        cur["stage"] = "pick"
        return
    q = cp.get("question") or cp.get("motion") or ""
    verdict = cp.get("standing") or ("carried" if cp.get("carried") else "rejected")
    tally = dict(cp.get("tally") or {})
    votes = dict(cp.get("votes") or {})
    spec = cp.get("spec")
    if isinstance(spec, dict) and spec.get("kind") and ctx.get("tid"):
        try:
            from db import council_division as cdiv
            from db import council_recs
            from db import matters
            key = matters.motion_key(spec["kind"], spec.get("args"))
            fk = spec.get("fiscal_key") or ""
            mid = (str(cp.get("matter_id") or "").strip()
                   or (f"fiscal:{ctx['tid']}:{fk}" if fk
                       else matters.matter_id_for(spec["kind"], spec.get("args"))))
            try:
                matters.mark_on_floor(conn, spec, False)
            except Exception as exc:
                print(f"[council] pending item not taken off floor: {exc}")
            if not ctx["settled"](spec) and not _rec_pending(conn, ctx["tid"], key):
                officer = ""
                try:
                    from db import finance_engine as fe
                    officer = cdiv._officer_cid(
                        conn, fe, fe._load_state(conn), ctx["tid"],
                        cdiv.MOTION_SEAT.get(spec["kind"], "steward"),
                        ctx["seated"], pid=ctx["pid"]) or ""
                except Exception:
                    officer = ""
                try:
                    sat = de.now_abs(conn)
                except Exception:
                    sat = 0
                rec = {
                    "key": key, "matter_id": mid,
                    "motion": {"kind": spec["kind"],
                               "args": dict(spec.get("args") or {}),
                               "line": q,
                               **({"fiscal_key": fk} if fk else {})},
                    "item_line": cp.get("effect_line") or q,
                    "verdict": verdict,
                    "votes": {c: (v.get("cast") if isinstance(v, dict) else v)
                              for c, v in votes.items() if v},
                    "reasons": {c: v.get("why") for c, v in votes.items()
                                if isinstance(v, dict) and v.get("why")},
                    "tally": {k: int(tally.get(k) or 0)
                              for k in ("for", "against", "abstain")},
                    "seated": list(ctx["seated"]),
                    "mover_id": ps.formal_mover() or ctx["chair"] or "",
                    "chair_id": ctx["chair"] or "",
                    "officer_cid": officer,
                    "ev_id": ctx["ev_id"], "sat_abs": int(sat),
                    "status": "pending", "by": "llm",
                }
                filed = council_recs.add(conn, ctx["tid"], rec)
                if filed is not None and key not in cur["recs"]:
                    cur["recs"].append(key)
            if key not in cur["taken"]:
                cur["taken"].append(key)
            if mid and mid not in cur["taken"]:
                cur["taken"].append(mid)
            cur["n"] = int(cur.get("n") or 0) + 1
        except Exception as exc:
            print(f"[council] pending division advice skipped: {exc}")
        ps.advise_motion(q, verdict, tally, spec=spec)
    else:
        if q:
            ps.advise_motion(q, verdict, tally)
        else:
            ps.set_phase(ps.PHASE_BETWEEN_MATTERS)
    cur["item"] = None
    cur["stage"] = "pick"
    print(f"[council] (without the lord) counted pending division moved to "
          f"advice: {q!r} ({verdict})")


def _adopt_floor(conn, cur, ctx):
    """The question the lord left STANDING when he walked out is heard first,
    and the item in hand continues: reconciled against the floor here (the
    lord may have divided it in person between two absences)."""
    ps = _ps()
    if ps.formal_phase() == ps.PHASE_COUNTED_PENDING:
        _settle_counted_pending(conn, cur, ctx)
        return None
    item = cur.get("item")
    motion = ps.formal_motion()
    spec = ps.formal_motion_spec()
    if item:
        # by identity: the floor's spec may carry derived keys (a press's
        # witnesses - matters.DERIVED_ARG_KEYS) the item's args do not
        if motion and spec and ps.same_spec(
                {"kind": spec.get("kind"), "args": spec.get("args")},
                {"kind": item.get("kind"), "args": item.get("args")}):
            if cur["stage"] == "divide" and ps.formal_phase() != ps.PHASE_DIVIDING:
                # hands that came down when he came back go up again afresh
                item["votes"], item["reasons"], item["voters"] = {}, {}, []
                item["div_n"] = None
            return item
        if item.get("motion"):
            # it was put, and has since left the floor in his presence
            print(f"[council] the item in hand was settled at the board: "
                  f"{item.get('line')!r}")
            cur["item"] = None
            cur["stage"] = "pick"
            return None
        return item          # picked, not yet put
    if motion:
        if not (spec and spec.get("kind")):
            # A FREE question (the lord's own words, no structured motion):
            # there is nothing a seal could carry out, so the table lets it
            # drop rather than advise on air.
            print(f"[council] a free question left on the floor is dropped: "
                  f"{motion!r}")
            ps.put_motion("")
            return None
        from db import matters
        key = matters.motion_key(spec["kind"], spec.get("args"))
        it = matters.item_for_spec(conn, ctx["tid"], spec) if ctx["tid"] else None
        fk = spec.get("fiscal_key") or ""
        mid = (it or {}).get("matter_id") or (
            f"fiscal:{ctx['tid']}:{fk}" if fk
            else matters.matter_id_for(spec["kind"], spec.get("args")))
        item = _make_item(mid, spec, motion, key)
        item["motion"] = motion
        item["mover"] = ps.formal_mover() or ctx["chair"] or ""
        item["stake"] = _stakes(conn, ctx, spec)
        item["debate_left"] = 1
        cur["item"] = item
        cur["taken"].append(key)
        cur["stage"] = "debate"
        if ps.formal_phase() == ps.PHASE_DIVIDING:
            ps.set_phase(ps.PHASE_DEBATE)
        print(f"[council] the table takes up the question he left: {motion!r}")
        return item
    return None


def _stakes(conn, ctx, spec):
    out = {}
    try:
        from db import matters
        for cid in ctx["seated"]:
            if cid in (ctx["chair"], ctx["pid"]):
                continue
            side = matters.council_stake_side(conn, ctx["pid"], ctx["tid"],
                                              spec, cid, ctx["seated"])
            if side in ("for", "against"):
                out[cid] = side
    except Exception as exc:
        print(f"[council] the stakes were not read: {exc}")
    return out


def _mech_vote(conn, ctx, cid, spec, tail):
    """THE MECHANICAL HAND: the shared stakes reader, else the keyed die
    (de.h01 of sitting|cid|matter - a replay lands the same way). The same
    two the old absent table voted with (council_session._absent_votes)."""
    side = None
    if spec and spec.get("kind") and ctx["pid"]:
        try:
            from db import matters
            side = matters.council_stake_side(conn, ctx["pid"], ctx["tid"], spec,
                                              cid, ctx["seated"])
        except Exception as exc:
            print(f"[council] stake vote skipped for {cid}: {exc}")
    if side in ("for", "against"):
        return side
    key = f"{ctx['ev_id']}|{cid}" + (f"|{tail}" if tail else "")
    return "for" if de.h01(key) < DIE_FOR else "against"


def _voters(conn, ctx):
    """The seated who vote: never the lord; the chair votes like every
    councillor (user 12-02) and his own cast decides an even table
    (_record); only souls with a sheet."""
    m = _main()
    if m is not None:
        try:
            from db import council_division as cdiv
            _p, by_id, voters = cdiv.division_roster(
                m, conn, ctx["seated"], ctx["chair"], player_id=ctx["pid"])
            _sheets["by_id"] = by_id
            return [v["id"] for v in voters]
        except Exception as exc:
            print(f"[council] the division's roster was not read: {exc}")
    return [c for c in ctx["seated"] if c != ctx["pid"]]


# ------------------------------------------------------- the steps' halves

def _put(conn, cur, ctx, item, text, player_id=None, locations=None):
    """THE CHAIR PUTS IT: the question on the floor, through the same door the
    in-person chair uses (put_question)."""
    spec = _spec(item)
    text = (text or "").strip() or item.get("line") or "the matter before us"
    put_question(conn, text, spec, item.get("matter_id"), ctx["chair"],
                 floor_spec=spec)
    item["motion"] = text
    item["mover"] = ctx["chair"] or ""
    item["stake"] = _stakes(conn, ctx, spec)
    voters = [c for c in ctx["seated"] if c not in (ctx["chair"], ctx["pid"])]
    item["debate_left"] = min(DEBATE_LINES_MAX, len(voters),
                              DEBATE_LINES_MIN + len(item["stake"]))
    chair_name = _names(conn, [ctx["chair"]]).get(ctx["chair"]) or "The chair"
    # Stage beat + the AI-phrased motion text (never canned spoken dialogue).
    _say(conn, cur, chair_name, ctx["chair"],
         f"*puts the question to the table.* {text}",
         player_id, locations)
    cur["stage"] = "debate"
    print(f"[council] (without the lord) the chair puts: {text}")


def put_question(conn, text, spec, matter_id=None, mover_id=None,
                 floor_spec=None):
    """THE ONE PUT (in-person chair and absent table alike): the question and
    its spec on the floor, its agenda item (`matter_id`) marked moved and the
    item behind `floor_spec` marked on the floor, the mover named. The spec is
    the matter's, never read out of the prose. A press_case goes on the floor
    with what carrying it will do (matters.enrich_press_spec: its witnesses,
    court and sitting day - keys that never change the motion's identity)."""
    ps = _ps()
    if spec and spec.get("kind") == "press_case":
        try:
            from db import matters
            spec = matters.enrich_press_spec(conn, matters.player_id(conn), spec)
        except Exception as exc:
            print(f"[council] the press was not enriched at the put: {exc}")
    ps.put_motion(text, spec)          # -> PHASE_DEBATE
    if matter_id or floor_spec:
        try:
            from db import matters
            if matter_id:
                matters.note_moved(matter_id)
            if floor_spec:
                matters.mark_on_floor(conn, floor_spec, True)
        except Exception as exc:
            print(f"[council] the agenda item was not marked on the floor: {exc}")
    ps.set_mover(mover_id)


def _pick_debater(conn, cur, ctx, item):
    """Who argues next: every seated councillor may (never the chair, never
    the lord), a stake weighs three times, nobody twice running, the least
    heard first - and a keyed die, so a replay picks the same."""
    pool = [c for c in ctx["seated"] if c not in (ctx["chair"], ctx["pid"])]
    by_id = _sheets.get("by_id") or {}
    if by_id:
        pool = [c for c in pool if c in by_id] or pool
    if not pool:
        return None
    last = item["spoke"][-1] if item.get("spoke") else None
    if len(pool) > 1 and last in pool:
        pool = [c for c in pool if c != last]
    spoken = {}
    for c in item.get("spoke") or ():
        spoken[c] = spoken.get(c, 0) + 1
    n = len(item.get("spoke") or ())

    def score(c):
        w = 3.0 if c in (item.get("stake") or {}) else 1.0
        return (w * (0.5 + de.h01(f"{ctx['ev_id']}|{item['key']}|{n}|{c}"))
                / (1 + spoken.get(c, 0)))
    return max(sorted(pool), key=score)


def _record(conn, cur, ctx, item, player_id=None, locations=None):
    """THE COUNT, AND THE RECORD - NOT THE DEED (module docstring, 5)."""
    from db import council_division as cdiv
    from db import matters
    ps = _ps()
    seated = ctx["seated"]
    names = _names(conn, seated + [ctx["chair"]])
    by_id = {c: {"name": n} for c, n in names.items()}
    motion = item.get("motion") or item.get("line") or ""
    cdiv.note_hands_down(conn, ctx.get("ev_id"), _spec(item))   # P10: a guest's hand, his walls only
    out = cdiv.tally_out(item["votes"], seated, ctx["chair"], by_id, motion)
    verdict = {"carried": "carried", "rejected": "rejected"}.get(
        out["standing"], "tied")
    casting = None
    if verdict == "tied":
        # AN EVEN TABLE WITHOUT THE LORD (user 12-02: "If I was not there then
        # it should be the chancellor"): the chair's casting vote - his own
        # cast - decides it; a chair who abstained lets the motion fall.
        verdict, _cast = cdiv.chair_casting(item["votes"], ctx["chair"])
        casting = {"by": "chair", "cid": ctx["chair"] or "", "cast": _cast}
        out["verdict"] = cdiv.casting_words(out["tally"], verdict, _cast)
        print(f"[council] (without the lord) the table is even; the chair's "
              f"casting vote ({_cast or 'none'}) - {verdict}")
    chair_name = names.get(ctx["chair"]) or "The chair"
    if ctx.get("live"):
        for speaker, text in cdiv.ceremony_lines(
                chair_name, motion, out["yeas"], out["nays"], out["abstained"],
                out["verdict"]):
            _say(conn, cur, speaker or chair_name,
                 ctx["chair"] if speaker else "", text, player_id, locations)
        ps.advise_motion(motion, verdict, out["tally"])
    spec = _spec(item)
    try:
        matters.mark_on_floor(conn, spec, False)   # off the floor, ON the agenda
    except Exception as exc:
        print(f"[council] the item was not taken off the floor: {exc}")
    officer = ""
    try:
        from db import finance_engine as fe
        officer = cdiv._officer_cid(
            conn, fe, fe._load_state(conn), ctx["tid"],
            cdiv.MOTION_SEAT.get(item["kind"], "steward"), seated,
            pid=ctx["pid"]) or ""
    except Exception as exc:
        print(f"[council] the officer of the seat was not read: {exc}")
    try:
        sat = de.now_abs(conn)
    except Exception:
        sat = 0
    rec = {"key": item["key"], "matter_id": item.get("matter_id") or "",
           "motion": {"kind": item["kind"], "args": dict(item["args"]),
                      "line": motion,
                      **({"fiscal_key": item["fiscal_key"]}
                         if item.get("fiscal_key") else {})},
           "item_line": item.get("line") or "",
           "verdict": verdict,
           "votes": {c: v for c, v in item["votes"].items()},
           "reasons": {c: r for c, r in (item.get("reasons") or {}).items() if r},
           "tally": dict(out["tally"]),
           "seated": list(seated), "mover_id": item.get("mover") or "",
           "chair_id": ctx["chair"] or "", "officer_cid": officer,
           "ev_id": ctx["ev_id"], "sat_abs": int(sat),
           "status": "pending", "by": "llm" if item.get("llm") else "mechanical",
           **({"casting": casting} if casting else {})}
    filed = None
    try:
        from db import council_recs
        filed = council_recs.add(conn, ctx["tid"], rec)
    except Exception as exc:
        print(f"[council] the table's advice was not filed: {exc}")
    if cur is not None:
        if filed is not None and item["key"] not in cur["recs"]:
            cur["recs"].append(item["key"])
        cur["n"] = int(cur.get("n") or 0) + 1
        cur["item"] = None
        cur["stage"] = "pick"
        cur["yield"] = True
    t = out["tally"]
    print(f"[council] (without the lord) {verdict}: {motion!r} "
          f"{t['for']}-{t['against']}-{t['abstain']} ({rec['by']}) - put to the "
          f"lord, not done")
    return rec


def _mechanical_item(conn, cur, ctx, item, player_id=None, locations=None):
    """Finish the item in hand with no model: put in the agenda's own words
    if it was not put, no further debate, every hand still down cast by the
    stakes reader else the keyed die, counted and recorded."""
    if ctx.get("live") and not item.get("motion"):
        _put(conn, cur, ctx, item, item.get("line"), player_id, locations)
    if not item.get("mover"):
        # the chair moves what nobody put (a headless sitting): the rec names
        # a mover cid, so the docket can offer it to him (bug inbox 10-21 eve)
        item["mover"] = ctx.get("chair") or ""
    if not item.get("voters"):
        item["voters"] = _voters(conn, ctx) if ctx.get("live") else [
            c for c in ctx["seated"] if c != ctx["pid"]]
    spec = _spec(item)
    for cid in item["voters"]:
        if cid not in item["votes"]:
            item["votes"][cid] = _mech_vote(conn, ctx, cid, spec,
                                            item.get("matter_id") or item["key"])
    return _record(conn, cur, ctx, item, player_id, locations)


def _take_next(conn, cur, ctx):
    """Pick the next item onto the cursor, or mark the sitting done."""
    if int(cur.get("n") or 0) >= _cap():
        cur["stage"] = "done"
        print(f"[council] (without the lord) the table has reached what one "
              f"sitting can ({_cap()}); the rest waits")
        return None
    item = _next_item(conn, cur, ctx)
    if item is None:
        cur["stage"] = "done"
        print("[council] (without the lord) the table has no more business")
        return None
    cur["item"] = item
    cur["taken"].append(item["key"])
    if item.get("matter_id"):
        cur["taken"].append(item["matter_id"])
    cur["stage"] = "put"
    return item


# ------------------------------------------------------- the pipeline job

class _Job:
    """One beat on the background slot. `run` is the ONLY thing the thread
    does: the model request, with no database."""

    def __init__(self, kind, key, call):
        self.kind = kind
        self.key = key
        self.call = call
        self.done = False
        self.result = None
        self.error = None
        self.t_queued = None
        self.gen = None
        self.extra = {}
        self.released = False

    def run(self, _evs=None):
        try:
            self.result = self.call()
        except BaseException as exc:      # surfaced to the commit, never lost
            self.error = exc
        finally:
            self.done = True
            if not self.released:        # a timed-out beat's slot was freed already
                self.released = True
                try:
                    _ie()._free_slot()
                except Exception:
                    pass


def _launch(job):
    global _job
    import tick_engine
    ie = _ie()
    ie._llm_inflight["cid"] = "council"
    ie._llm_inflight["since"] = time.monotonic()
    job.t_queued = time.monotonic()

    def council_beat(_evs, _j=job):     # the name the quit-time job log shows
        _j.run(_evs)

    if tick_engine.queue_background(council_beat):
        _job = job
        return True
    ie._llm_inflight["cid"] = None
    return False


def _drop_job(why):
    global _job
    job, _job = _job, None
    if job is None:
        return None
    if job.gen is not None:
        try:
            job.gen.close()
        except Exception:
            pass
    print(f"[council] the table's beat in flight was discarded - {why}")
    return job


def _slot_id():
    m = _main()
    return getattr(m, "BACKGROUND_SLOT_ID", None) if m is not None else None


def _start_put(conn, cur, ctx, item, ai_client):
    from db import council_division as cdiv
    ps = _ps()
    chair_name = _names(conn, [ctx["chair"]]).get(ctx["chair"]) or "The chair"
    chair_voice, chair_who = "", ""
    if ctx.get("chair"):
        crow = _one(conn, "MATCH (c:Character {id: $id}) "
                          "RETURN coalesce(c.voice_profile, ''), "
                          "coalesce(c.personality_description, '')",
                    {"id": ctx["chair"]})
        if crow:
            chair_voice = str(crow[0] or "")
            chair_who = str(crow[1] or "")
    hist = list(_history(cur))
    decided = ps.formal_decided()
    line = item.get("line") or ""
    slot = _slot_id()
    spec = _spec(item)
    # what carrying it will really do, read here on the request thread (the
    # in-person chair's own facts - main.council_chair_motion)
    effect = cdiv._resolve_effect_facts(conn, spec)
    job = _Job("put", item["key"], lambda: cdiv.propose_motion(
        ai_client, chair_name, line, hist, decided=decided, slot_id=slot,
        effect_facts=effect, spec=spec, chair_voice=chair_voice,
        chair_who=chair_who))
    return _launch(job)


def _start_debate(conn, cur, ctx, item, ai_client):
    """A councillor's line on the question, built by the scene line builder
    (parley_turn.resolve_turn_steps) on the request thread; only the model
    call goes to the thread."""
    m = _main()
    if m is None:
        return False
    import parley_session as ps_mod
    import parley_turn as pt
    seated = set(ctx["seated"]) - {ctx["pid"]}
    _p, all_db = m.fetch_characters(conn, scene_ids=seated)
    cast = [c for c in all_db if c["id"] in seated]
    npc_dict = {c["id"]: c for c in cast}
    _sheets["key"] = item["key"]
    _sheets["by_id"] = npc_dict
    speaker = _pick_debater(conn, cur, ctx, item)
    if speaker is None or speaker not in npc_dict:
        item["debate_left"] = 0
        return None             # nobody left to argue it: on to the division
    winner = npc_dict[speaker]
    hist = _history(cur)
    last = hist[-1] if hist else None
    actor = None
    if last is not None:
        lid = getattr(last[1], "speaker_id", None)
        actor = npc_dict.get(lid) if lid != speaker else None
    sess = ps_mod.NpcParley(sorted(seated))
    sess.history.extend(list(hist))
    sess.scene_tone = "council"          # npc_scene.LENGTH_RULES['council']
    sess.label_maps = {}
    sess.spoke_count = dict(cur.get("spoke_count") or {})
    seed_n = len(sess.history)
    gen = pt.resolve_turn_steps(
        m, conn, ai_client, None, cast, npc_dict, cast, winner,
        {"bid": 10, "interrupt": False, "motive": "The question before the table."},
        actor=actor, source_text=(last[1] if (last is not None and actor) else None),
        trade_side_effects=False, full_brackets=False, sniff_acts=False,
        sess=sess, system_extra=None, tag="council")
    try:
        req = next(gen)
    except StopIteration:
        item["debate_left"] = int(item.get("debate_left") or 0) - 1
        return None
    try:
        plan = req.build()
    except BaseException:
        gen.close()
        raise
    job = _Job("debate", item["key"], lambda: req.call(plan))
    job.gen = gen
    job.extra = {"sess": sess, "seed_n": seed_n, "speaker": speaker}
    if _launch(job):
        return True
    gen.close()
    return False


def _poll_head(conn, cur, ctx, item):
    from db import council_division as cdiv
    hk = (item["key"], item.get("div_n"))
    head = _heads.get(hk)
    if head is None:
        names = _names(conn, [ctx["chair"], item.get("mover")])
        chair_name = names.get(ctx["chair"]) or "The chair"
        mover_name = names.get(item.get("mover")) or chair_name
        # THE TRANSCRIPT IS SNAPSHOT AT THE CALL (council_division's cache
        # law 3): only the lines said before the division was called, so the
        # head is byte-identical for every voter, a reload included.
        n = item.get("div_n")
        rows = [r for r in cur.get("lines") or ()
                if n is None or (len(r) > 4 and int(r[4]) <= int(n))]
        lines = list(_history({"lines": rows}))
        facts = ""
        try:
            facts = cdiv.table_facts(conn, _spec(item))
        except Exception:
            facts = ""
        head = cdiv.poll_head(item.get("motion") or item.get("line") or "",
                              chair_name, mover_name, lines, facts=facts)
        _heads.clear()
        _heads[hk] = head
    return head


def _start_poll(conn, cur, ctx, item, ai_client):
    from db import council_division as cdiv
    m = _main()
    cid = next((c for c in item["voters"] if c not in item["votes"]), None)
    if cid is None:
        return False
    by_id = _sheets.get("by_id") if _sheets.get("key") == item["key"] else None
    if not by_id or cid not in by_id:
        _p, all_db = m.fetch_characters(conn, scene_ids=set(item["voters"]))
        by_id = {c["id"]: c for c in all_db}
        _sheets["key"], _sheets["by_id"] = item["key"], by_id
    n = by_id.get(cid)
    if n is None:
        item["votes"][cid] = _mech_vote(conn, ctx, cid, _spec(item),
                                        item.get("matter_id") or item["key"])
        return False
    head = _poll_head(conn, cur, ctx, item)
    dossier = ""
    try:
        dossier = m._voter_dossier(cid, ctx["pid"], item.get("mover") or None)
    except Exception as exc:
        print(f"[council] {cid}'s dossier was not read: {exc}")
    _subj_id = cdiv._motion_subject_id(conn, _spec(item), seated=ctx["seated"], title_id=ctx["tid"], pid=ctx["pid"])
    tail = cdiv.voter_block(n, dossier, conn=conn, mover_id=item.get("mover") or "", subject_id=_subj_id, lord_id=ctx["pid"] or "")
    slot = _slot_id()
    sup, sup_reason = cdiv.supporter_cast_with_reason(
        conn, ctx["pid"], ctx["tid"], _spec(item), cid, seated=ctx["seated"])
    vname = n.get("name") or ""
    job = _Job("poll", item["key"], lambda: cdiv.poll_one(
        ai_client, head, tail, slot_id=slot,
        forced_cast=sup, forced_reason=sup_reason,
        voter_name=vname, voter_id=cid))
    job.extra = {"cid": cid}
    return _launch(job)


def _fail(cur, why):
    cur["fails"] = int(cur.get("fails") or 0) + 1
    print(f"[council] (without the lord) a beat failed - {why} "
          f"({cur['fails']}/{LLM_FAIL_LIMIT})")
    if cur["fails"] >= LLM_FAIL_LIMIT and not cur.get("mech"):
        cur["mech"] = True
        print("[council] (without the lord) the voice keeps failing: the rest "
              "of the sitting is taken mechanically")


def _commit(conn, job, player_id=None, locations=None):
    ps = _ps()
    cur = ps.absent_cursor()
    if not cur or not _valid(cur):
        return None
    item = cur.get("item")
    if item is None or item.get("key") != job.key:
        print("[council] a beat came back for an item no longer in hand - discarded")
        if job.gen is not None:
            try:
                job.gen.close()
            except Exception:
                pass
        return "stale"
    ctx = _ctx(conn, player_id)
    if job.kind == "put":
        text = job.result if (job.error is None and isinstance(job.result, str)) else ""
        if not text:
            _fail(cur, f"the chair could not phrase it ({job.error!r})"
                  if job.error else "the chair had nothing to put")
        else:
            item["llm"] = True
        _put(conn, cur, ctx, item, text, player_id, locations)
        return "put"
    if job.kind == "debate":
        sess = job.extra["sess"]
        seed_n = job.extra["seed_n"]
        speaker = job.extra["speaker"]
        try:
            if job.error is not None:
                job.gen.throw(job.error)
            else:
                job.gen.send(job.result)
            job.gen.close()
        except StopIteration:
            pass
        except Exception as exc:
            print(f"[council] a debate line failed: {exc!r}")
        m = _main()
        fallback = getattr(m, "FALLBACK_SPEECH", None) if m else None
        said = 0
        for row in list(sess.history)[seed_n:]:
            try:
                spk, text = row[0], row[1]
            except Exception:
                continue
            if not str(text or "").strip() or (fallback and str(text).strip() == fallback):
                continue
            cid = getattr(text, "speaker_id", None) or speaker
            _say(conn, cur, spk, cid, text, player_id, locations)
            said += 1
        if said:
            item["llm"] = True
        else:
            _fail(cur, "the councillor found no words")
        item["spoke"].append(speaker)
        sc = cur.setdefault("spoke_count", {})
        sc[speaker] = int(sc.get(speaker) or 0) + 1
        item["debate_left"] = int(item.get("debate_left") or 0) - 1
        return "debate"
    if job.kind == "poll":
        from db import council_division as cdiv
        cid = job.extra["cid"]
        got = job.result if (job.error is None and isinstance(job.result, dict)) else None
        spec = _spec(item)
        if not got:
            _fail(cur, f"{cid} gave no answer ({job.error!r})" if job.error
                  else f"{cid} gave no answer")
            cast, why, note = _mech_vote(conn, ctx, cid, spec,
                                         item.get("matter_id") or item["key"]), "", ""
        else:
            cast, why, note = got["cast"], got.get("why") or "", got.get("note") or ""
            item["llm"] = True
        sup = cdiv.supporter_cast(conn, ctx["pid"], ctx["tid"], spec, cid,
                                  seated=ctx["seated"])
        if sup:
            cast = sup                     # SUPPORTS: fed by the skim
        item["votes"][cid] = cast
        if why:
            item["reasons"][cid] = why
        name = _names(conn, [cid]).get(cid) or "someone"
        print(f"[council] (without the lord) {name} votes {cast}"
              + (f" - {why[:80]}" if why else ""))
        if why:
            # said aloud at the board if asked: a bubble for a watching lord,
            # not a line of the transcript (the poll's head must not move)
            try:
                pid = ctx["pid"]
                m = _main()
                locs = locations if locations is not None else (
                    getattr(m, "character_locations", None) or {})
                if pid and locs.get(pid) == ps.formal_room():
                    from db import npc_scene
                    npc_scene.show_line("council", cid, name, why)
            except Exception:
                pass
        if note:
            try:
                m = _main()
                if m is not None:
                    m._write_vote_memory(cid, item.get("motion") or "", cast, note)
            except Exception as exc:
                print(f"[division] {cid} kept no note: {exc}")
        if all(c in item["votes"] for c in item["voters"]):
            _record(conn, cur, ctx, item, player_id, locations)
        return "poll"
    return None


# ------------------------------------------------------------ the pump's

def pump_apply(conn, fort_id, locations, roster, player_id, events_out, now_min):
    """(a) of the pump, for the table's beat: commit an answered beat on the
    request thread; drop one that never answers (the step is then taken
    mechanically on the next pump)."""
    job = _job
    if job is None:
        return None
    if not job.done:
        waited = time.monotonic() - (job.t_queued or time.monotonic())
        if waited > JOB_MAX_S:
            _drop_job(f"the model never answered in {waited:.0f}s")
            # It may never return: free the slot now, and mark the job so its
            # late `finally` does not free a later beat's.
            job.released = True
            try:
                _ie()._free_slot()
            except Exception:
                pass
            cur = _ps().absent_cursor()
            if cur and _valid(cur):
                _fail(cur, "a beat timed out")
        return None
    _drop_job_quiet()
    ps = _ps()
    if not ps.formal_is_council():
        return "stale"
    m = _main()
    if m is not None and ps.lord_at_board(m, player_id):
        print("[council] the lord is back at the board: the table's beat is "
              "discarded")
        if job.gen is not None:
            try:
                job.gen.close()
            except Exception:
                pass
        return "stale"
    try:
        return _commit(conn, job, player_id, locations)
    except Exception as exc:
        print(f"[council] the table's beat could not be committed: {exc!r}")
        traceback.print_exc()
        cur = ps.absent_cursor()
        if cur and _valid(cur):
            _fail(cur, "the commit failed")
        return "failed"


def _drop_job_quiet():
    global _job
    _job = None


def pump_step(conn, fort_id, locations, roster, player_id, events_out,
              ai_client, now_min, hold=False):
    """(b) of the pump: the table's next step, while a council sits without
    the lord. Returns "none" (no such sitting, its business done, or the
    breath between two items - the keep takes its turn), "started" (a beat is
    in flight, or a mechanical step was taken) or "blocked" (a beat wants the
    slot and cannot have it this pump: the item holds the floor)."""
    ps = _ps()
    if not ps.formal_is_council():
        return "none"
    m = _main()
    if m is None or ps.lord_at_board(m, player_id):
        return "none"
    cur = _cursor(now_min)
    if cur is None or cur.get("stage") == "done":
        return "none"
    if _job is not None:
        return "blocked"
    # THE TABLE SITS BEFORE IT WORKS (live smoke 10-21: convened with all ten
    # still on the stairs, the table debated and divided in an empty hall).
    # Nothing is put until half the seated stand in the hall; a sitting that
    # rises before they come takes its business mechanically (catch_up).
    if not _quorum(locations):
        if not cur.get("waiting"):
            cur["waiting"] = True
            print("[council] (without the lord) the table waits for its "
                  "members to take their seats")
        return "none"
    if cur.pop("waiting", None):
        print("[council] (without the lord) the table is seated; the business begins")
    if cur.get("yield"):
        cur["yield"] = False
        return "none"
    mech = _mechanical(ai_client, cur)
    if not mech:
        if hold:
            return "blocked"
        try:
            if ps.player_turn_inflight():
                return "blocked"     # one GPU: his own reply first
        except Exception:
            pass
        if _ie()._slot_busy():
            return "blocked"
    try:
        return _step(conn, cur, player_id, ai_client, now_min, mech, locations)
    except Exception as exc:
        print(f"[council] the table's step failed: {exc!r}")
        traceback.print_exc()
        _fail(cur, "the step failed")
        return "none"


def _quorum(locations):
    """Half the seated (and at least one) stand in the sitting's room."""
    ps = _ps()
    room = ps.formal_room()
    seated = list(ps.formal_seated() or ())
    if not room or not seated or not locations:
        return True              # nothing to wait on: never stall the table
    here = sum(1 for c in seated if locations.get(c) == room)
    return here >= 1 and here * 2 >= len(seated)


def _step(conn, cur, player_id, ai_client, now_min, mech, locations):
    ctx = _ctx(conn, player_id)
    item = _adopt_floor(conn, cur, ctx)
    if item is None:
        item = _take_next(conn, cur, ctx)
        if item is None:
            return "none"
    if mech:
        _mechanical_item(conn, cur, ctx, item, player_id, locations)
        return "started"
    if cur["stage"] == "put":
        if _start_put(conn, cur, ctx, item, ai_client):
            return "started"
        return "blocked"
    if cur["stage"] == "debate":
        if int(item.get("debate_left") or 0) > 0:
            got = _start_debate(conn, cur, ctx, item, ai_client)
            if got:
                return "started"
            if got is False:
                return "blocked"     # the slot would not take it: next pump
            if int(item.get("debate_left") or 0) > 0:
                return "started"
        cur["stage"] = "divide"
    if cur["stage"] == "divide":
        if item.get("div_n") is None:
            item["voters"] = _voters(conn, ctx)
            item["div_n"] = int(cur.get("seq") or 0)
            _ps().set_phase(_ps().PHASE_DIVIDING)
            print(f"[council] (without the lord) the division is called on "
                  f"{item.get('motion')!r} ({len(item['voters'])} to vote)")
        if all(c in item["votes"] for c in item["voters"]):
            _record(conn, cur, ctx, item, player_id, locations)
            return "started"
        if _start_poll(conn, cur, ctx, item, ai_client):
            return "started"
        if all(c in item["votes"] for c in item["voters"]):
            _record(conn, cur, ctx, item, player_id, locations)
            return "started"
        return "blocked"
    return "none"


# ------------------------------------------------ the clock, the rejoin

def catch_up(conn, now_min=None, why="the hour is out", player_id=None):
    """THE HOUR WAS LOST TO ONE STEP (the lord walked the castle: thirty
    minutes in one stride; he slept; he rode out): the items the table did not
    reach are taken now, mechanically, bounded by the sitting's reach - so an
    hour lost to the clock never means nothing decided. A beat in flight is
    dropped; its item is finished here. Returns how many items it recorded."""
    ps = _ps()
    if not ps.formal_is_council():
        return 0
    cur = _cursor(now_min)
    if cur is None or cur.get("stage") == "done":
        return 0
    if _job is not None:
        # The slot is freed by the worker's own `finally` when its call
        # returns (Argon 10-21: freeing it here let a second beat start while
        # the first was still on the GPU, then the first freed the second's).
        _drop_job(why)
    ctx = _ctx(conn, player_id)
    done = 0
    for _ in range(_cap() + 1):
        if cur.get("stage") == "done":
            break
        item = _adopt_floor(conn, cur, ctx) or _take_next(conn, cur, ctx)
        if item is None:
            break
        _mechanical_item(conn, cur, ctx, item, player_id)
        done += 1
    cur["yield"] = False
    if done:
        print(f"[council] (without the lord) {why}: {done} item(s) taken "
              f"mechanically before the rising")
    return done


def on_rejoin():
    """The lord is back at the board (parley_session.set_excused(None)): the
    beat in flight is dropped, hands half raised come down (the division is
    his to call again), and what was said while he was away is carried into
    his own transcript. The cursor stays: excused again, the item in hand
    continues."""
    ps = _ps()
    if _job is not None:
        # The slot is freed by the worker's own `finally` when its call
        # returns (Argon 10-21: freeing it here let a second beat start while
        # the first was still on the GPU, then the first freed the second's).
        _drop_job("the lord is back at the board")
    cur = ps.absent_cursor()
    if not cur or not _valid(cur):
        return
    item = cur.get("item")
    if ps.formal_phase() == ps.PHASE_DIVIDING:
        ps.set_phase(ps.PHASE_DEBATE)
    if item and cur.get("stage") == "divide":
        item["votes"], item["reasons"], item["voters"] = {}, {}, []
        item["div_n"] = None
        cur["stage"] = "debate"
    if cur.get("stage") == "done":
        # back at the board, the agenda is his again: nothing is "done"
        # until he leaves once more and the table looks afresh
        cur["stage"] = "pick"
    m = _main()
    hist = getattr(m, "session_history", None) if m else None
    if hist is None:
        return
    try:
        from db import when as _when
        new = [r for r in cur.get("lines") or ()
               if len(r) > 4 and int(r[4]) > int(cur.get("carried_seq") or 0)]
        if new:
            hist.extend([(r[0], _when.Said(r[1], r[2], speaker_id=(r[3] or None)))
                         for r in new])
            cur["carried_seq"] = int(cur.get("seq") or 0)
            print(f"[council] {len(new)} line(s) of the table's talk carried "
                  f"back to the lord")
    except Exception as exc:
        print(f"[council] the table's talk was not carried back: {exc}")


def end_sitting():
    """The sitting rose (main._rise_the_sitting): nothing of it stays in
    flight. The cursor goes with the register (set_formal(False))."""
    if _job is not None:
        # The slot is freed by the worker's own `finally` when its call
        # returns (Argon 10-21: freeing it here let a second beat start while
        # the first was still on the GPU, then the first freed the second's).
        _drop_job("the council rose")
    _heads.clear()
    _sheets["key"], _sheets["by_id"] = None, {}


# ------------------------------------------------ the record, told

def recs_of(conn, tid, keys):
    out = []
    if not tid:
        return out
    try:
        from db import council_recs
        for k in keys or ():
            r = council_recs.get(conn, tid, k)
            if r:
                out.append(r)
    except Exception as exc:
        print(f"[council] the table's advice was not read: {exc}")
    return out


def account(recs):
    """What the table advised, in fixed narration (the account the household
    is told and the page's word carries; never a soul's voice). Returns
    (text, items, verdict)."""
    texts, items = [], []
    for r in recs:
        mo = r.get("motion") or {}
        line = r.get("item_line") or mo.get("line") or "a matter"
        tl = r.get("tally") or {}
        f, a = int(tl.get("for") or 0), int(tl.get("against") or 0)
        v = r.get("verdict")
        _cv = " on the chair's casting vote" if r.get("casting") else ""
        if v == "carried":
            texts.append(f"The table would carry {line} ({f} to {a}{_cv}), and "
                         f"puts it to the lord to seal.")
        elif v == "rejected":
            texts.append(f"The table would turn down {line} ({f} to {a}{_cv}); "
                         f"it waits on the lord's word.")
        else:
            texts.append(f"The table was even on {line}; it is the lord's to "
                         f"decide.")
        items.append({"matter_id": r.get("matter_id") or r.get("key"),
                      "kind": mo.get("kind", ""), "verdict": v,
                      "applied": False, "from_agenda": True, "line": line,
                      "votes": dict(r.get("votes") or {}),
                      "key": r.get("key"), "by": r.get("by")})
    verdict = "advised" if recs else ""
    return " ".join(texts), items, verdict


def headless_sitting(conn, ev_id, seated, chair, pid, title_id, now_min,
                     baked_spec=None, baked_line="", baked_matter_id=""):
    """A SITTING THE LORD NEVER CAME TO (council_session.sit_without_lord):
    the same table, mechanically - the agenda taken in order, bounded by the
    sitting's reach, every item ADVISED (a pending recommendation), nothing
    enacted. The register is not live for it, so nothing is put on a floor.
    Returns (account text, items, verdict) as `account`."""
    if not title_id:
        return "", [], ""
    seated = [c for c in seated if c]
    cur = {"v": 1, "stage": "pick", "n": 0, "taken": [], "item": None,
           "lines": [], "seq": 0, "carried_seq": 0, "recs": [], "fails": 0,
           "mech": True, "yield": False, "pruned": False, "spoke_count": {}}
    ctx = {"ev_id": ev_id or "", "seated": sorted(seated),
           "chair": chair or (sorted(seated)[0] if seated else None),
           "pid": pid, "tid": title_id, "live": False,
           "baked": {"spec": baked_spec, "line": baked_line or "",
                     "matter_id": baked_matter_id or ""},
           "settled": lambda _s: False}
    for _ in range(_cap() + 1):
        item = _take_next(conn, cur, ctx)
        if item is None:
            break
        _mechanical_item(conn, cur, ctx, item)
    return account(recs_of(conn, title_id, cur["recs"]))


# ------------------------------------------------ the letter (orchestrator)

def letter_facts(conn, sitting):
    """THE FACTS THE CHAIR'S LETTER IS WRITTEN FROM (plan D3) - a dict, no
    prose: who sat, where, how long, and for each item the matter, the motion
    as put, the verdict, the tally and each voice's gist. `sitting` is the
    rising's own record: {"ev_id", "chair_id", "seated", "room_id",
    "title_id", "keys", "started_abs", "rose_abs"}."""
    s = sitting or {}
    seated = list(s.get("seated") or ())
    chair = s.get("chair_id") or ""
    names = _names(conn, seated + [chair])
    room = ""
    if s.get("room_id"):
        row = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.name",
                   {"r": s["room_id"]})
        room = (row or [""])[0] or ""
    items = []
    for r in recs_of(conn, s.get("title_id") or "", s.get("keys") or ()):
        mo = r.get("motion") or {}
        items.append({
            "matter": r.get("item_line") or mo.get("line") or "",
            "motion": mo.get("line") or "",
            "kind": mo.get("kind") or "",
            "verdict": r.get("verdict"),
            "tally": dict(r.get("tally") or {}),
            "for": [names.get(c) or c for c, v in (r.get("votes") or {}).items()
                    if v == "for"],
            "against": [names.get(c) or c for c, v in (r.get("votes") or {}).items()
                        if v == "against"],
            "abstained": [names.get(c) or c for c, v in (r.get("votes") or {}).items()
                          if v == "abstain"],
            "gist": {names.get(c) or c: w for c, w in (r.get("reasons") or {}).items()
                     if w},
            "by": r.get("by"), "key": r.get("key"),
            # an even table the chair's casting vote decided (user 12-02):
            # {by: 'chair', cid, cast} - data for the letter, no words
            "casting": r.get("casting") or None,
            # the docket card the advice overlays: the minutes letter carries it so
            # the lord may seal from the letter (bf1104d, user 11-04)
            "matter_id": r.get("matter_id") or "",
            "court": _press_court(conn, mo) if r.get("verdict") == "carried" else ""})
    started, rose = s.get("started_abs"), s.get("rose_abs")
    return {"chair": {"cid": chair, "name": names.get(chair) or ""},
            "seated": [{"cid": c, "name": names.get(c) or ""} for c in seated],
            "room": room,
            "sat_minutes": (max(0, int(rose) - int(started))
                            if started is not None and rose is not None else None),
            "items": items}


def _press_court(conn, motion):
    """The court a carried press_case would go before once sealed ('hall',
    'shire', 'church'), '' for any other motion. No date: the minutes wait on
    the lord's seal, and a sitting named now could be past by then."""
    if (motion or {}).get("kind") != "press_case":
        return ""
    try:
        from db import matters
        from db import justice_engine as je
        deed, _did, accused, _case = matters._press_target(conn, motion.get("args"))
        if not deed:
            return ""
        return je.court_for(conn, accused, deed.get("crime_key") or None,
                            deed_id=deed.get("id") or "",
                            county_id=deed.get("county_id") or "")
    except Exception as exc:
        print(f"[council] the minutes' court was not read: {exc}")
        return ""


def write_letter(conn, ai_client, facts, chair_id=None, lord_id=None):
    """The chair's letter to the lord (plan D3): the sitting's minutes as a
    form, at once, and the chair's own note above them written by the model
    or not at all (db/council_cover.py - no canned voice; the matters still
    stand in the docket either way). Returns the letter id, or None."""
    # The minutes go at once as a form; the chair's own note above them is
    # the model's, on the ambient slot, or there is none (db/council_cover).
    from db import council_cover
    return council_cover.send(conn, ai_client, facts,
                              chair_id or (facts.get("chair") or {}).get("cid"),
                              lord_id)
