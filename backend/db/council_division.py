"""
THE DIVISION — a council votes in ONE breath, not one turn at a time.

Rule 7e made a vote a JSON key on a councillor's OWN turn: a soul declared for
or against only when the bidding round happened to hand them the floor. A table
of eight therefore needed eight turns to divide, and since the player's only way
to pass the floor is the yield button, the lord had to sit clicking "hold your
tongue" through his own council to find out what it had decided. Reported from
play, in as many words: "I have to click hold my tongue a bunch of times for
people to vote."

A division is not a debate. It is a procedure, and procedures resolve at once:
the chair puts the question, hands go up, hands go down, the count is read. So
this asks EVERY seated councillor to declare in a single call — the same shape
as the bidding arbiter, which has always scored the whole table in one pass.

The debate that comes before it is untouched: souls still argue turn by turn,
still persuade one another, and the division reads that transcript before it
counts. Rule 7e's per-turn key also still stands — a councillor who declares
himself mid-argument has his vote honoured, and this pass will not overwrite a
vote already cast (a man who has nailed his colours up does not get to quietly
change them when the hands go up).
"""
import datetime
import json
import os
import threading

from db import secret_store as _secrets
from db import when as _when

# THE CHAIR VOTES LIKE EVERY COUNCILLOR (user 12-02: "the chancellor also
# doesn't vote, which probably should happen. Can't have two deciding votes!").
# His hand is counted with the rest. An even table is decided by ONE casting
# vote: the lord's when he sits (main.council_casting_vote), the chair's own
# cast when the table sits without him (council_absent._record ->
# chair_casting).

_LEGAL = ("for", "against", "abstain")


def _card(n):
    """A lean voting card. The bid prompt's full dossier is far too much for a
    question that wants one word and half a line — but WHO a soul is decides
    which way they go, so office, temperament, goals and their standing with
    the lord all ride."""
    traits = ", ".join((n.get("visible_traits") or [])[:4]) or "nothing marked"
    goals = "; ".join((n.get("goals") or [])[:2]) or "no stated ambition"
    return (
        f"{n.get('name') or 'someone'} — {n.get('role_desc') or 'of the household'}, "
        f"aged {n.get('age') or '?'}\n"
        f"  temperament: {traits}\n"
        f"  wants: {goals}\n"
    )


def call_division(client, motion, voters, chair_name, history_lines,
                  already_cast=None, slot_id=None):
    """Every seated voice declares at once.

    `voters` is a list of character dicts (the same shape the bid prompt gets).
    `already_cast` maps cid -> 'for'/'against'/'abstain' for souls who declared
    during the debate; those are reported back unchanged and are NOT re-asked.

    Returns {cid: {"cast": str, "why": str}} for everyone who answered. A soul
    the model omits is left out entirely rather than guessed at — an unrecorded
    vote is an abstention by silence, and the caller decides what that means.
    """
    already_cast = already_cast or {}
    fresh = [n for n in voters if n["id"] not in already_cast]
    if not fresh:
        return {}

    cards = "".join(_card(n) for n in fresh)
    # The debate as every transcript prompt shows it (db/when.py): each line
    # with the clock it was said at, gaps as bare beats.
    transcript = _when.render_transcript((history_lines or [])[-12:])

    system_prompt = (
        "You are the Narrative Director for a historically grounded medieval "
        "court simulator set in 1066. The chair of a lord's council has put a "
        "question to the table and called for a show of hands. Every councillor "
        "below must now declare.\n\n"
        "HOW A COUNCILLOR DECIDES:\n"
        "- Vote as THIS ONE PERSON, never as the room. Their office, their "
        "interests, what the question costs them and theirs, who at this table "
        "they owe and who they resent.\n"
        "- A steward counts the silver, a marshal counts the spears, a priest "
        "weighs it by the faith, a kinsman may vote his grudge.\n"
        "- Weigh what was actually SAID in the debate below. A councillor who "
        "was argued round should vote the way he was argued, and one whose "
        "objection went unanswered should not fold.\n"
        "- 'abstain' is for a soul who will not be drawn — too conflicted, too "
        "cautious, or with too much to lose either way. It is a real answer, "
        "not a failure to choose, but it should be the rarer one.\n"
        "- A councillor MAY vote against his own lord if he truly thinks him "
        "wrong. Loyalty bends the odds; it does not decide them.\n\n"
        "'why' is HALF A LINE in that soul's own voice — what moved them, not a "
        "summary of the motion. Never quote another councillor verbatim.\n\n"
        "Output the raw JSON block directly and immediately, no preamble, no "
        "reasoning, no <|think|> tags. Begin with the opening brace, matching:\n"
        "{\n"
        "  \"Councillor Name\": {\n"
        "    \"why\": \"<half a line, their own voice>\",\n"
        "    \"cast\": \"for\" | \"against\" | \"abstain\"\n"
        "  },\n"
        "  ...\n"
        "}\n\n"
        "THE COUNCILLORS AT THE BOARD:\n"
        + cards
    )
    user_prompt = (
        f"The chair, {chair_name}, has put this question to the table:\n"
        f"\"{motion}\"\n\n"
        + (f"The debate so far:\n{transcript}\n" if transcript else "")
        + "Every councillor named above declares now. Output the JSON. "
          "Begin immediately with the opening curly brace."
    )

    extra = {"thinking_budget_tokens": 0}
    if slot_id is not None:
        extra["id_slot"] = slot_id
    resp = client.chat.completions.create(
        model="default",
        messages=[{"role": "system", "content": system_prompt},
                  {"role": "user", "content": user_prompt}],
        response_format={"type": "json_object"},
        temperature=0.4,          # a division is judgement, not dice
        timeout=40.0,
        max_tokens=900,
        extra_body=extra,
    )
    raw = resp.choices[0].message.content or ""
    reasoning = getattr(resp.choices[0].message, "reasoning_content", "") or ""
    return _parse(f"{reasoning}\n{raw}".strip(), fresh)


# ---------------------------------------------------------------------------
# THE POLLED DIVISION — one call per soul, with that soul's whole self in it.
#
# `call_division` above asks the model for the entire table in one answer, and
# it has one fatal quality: the model can see every voter at once, so the
# second vote rhymes with the first and a table of ten resolves into two tidy
# blocs. It reads like one mind sorting people into piles, because it is.
#
# Polling each councillor separately costs N calls and buys two things:
#
#   * INDEPENDENCE. Nothing in call 4 knows what call 3 decided, so the votes
#     are genuinely separate judgements rather than a pattern being completed.
#   * THE WHOLE SOUL. A lean card fits ten to a prompt; a full sheet — goals,
#     secret, memories, what they think of the lord and of the man who moved
#     the motion — does not. One soul at a time, it does.
#
# It is affordable because of the prompt's SHAPE, which is the same trick the
# dialogue prompt plays with DLG_STATIC: everything shared goes FIRST and is
# byte-identical across the whole poll (the rules, the motion, the transcript),
# and only the tail — this one soul — differs. llama.cpp reuses the longest
# common prefix within a slot, so councillor #7 prefills their own sheet and
# nothing else.
#
# THREE THINGS SILENTLY DESTROY THAT and are enforced by the caller:
#   1. The calls must run SEQUENTIALLY ON ONE SLOT. Fired concurrently they
#      scatter across slots and every one re-prefills the shared head.
#   2. NOT the dialogue slot. That slot holds an ~11k-token cached prefix; a
#      division there evicts it and every later council turn pays full prefill.
#   3. The transcript is SNAPSHOT once. If it grows mid-poll the shared head
#      changes and the cache breaks from that point on.
# ---------------------------------------------------------------------------

POLL_SYSTEM_HEAD = (
    "You are voicing ONE member of a lord's council in 1066, at the moment the "
    "chair has called for a show of hands. You are not narrating the meeting "
    "and you are not deciding for anyone else: you answer as this one person, "
    "and nobody else's vote is yours to cast.\n\n"
    "HOW THIS SOUL DECIDES:\n"
    "- Their office first. A steward counts the silver, a marshal counts the "
    "spears, a priest weighs it by the faith, a captain counts his men.\n"
    "- Then their interests. What does this cost them, their family, their "
    "lands, their standing? Who at this table do they owe, and who have they "
    "not forgiven?\n"
    "- Then what was actually SAID below. A councillor argued round should "
    "vote the way he was argued; one whose objection went unanswered should "
    "not fold because the room is against him.\n"
    "- Their temperament decides HOW they hold a position, not whether they "
    "have one. A timid soul may still vote against his lord — quietly, and "
    "hating it.\n"
    "- 'abstain' is a real answer for a soul too conflicted or with too much "
    "to lose either way. It is not the safe default and should be the rarer "
    "choice.\n"
    "- They MAY vote against their own lord if they truly think him wrong. "
    "Loyalty and fear bend the odds; they do not decide the question.\n\n"
    "WHAT YOU RETURN (in THIS exact key order — reason first, then declare):\n"
    "- 'note': one sentence they would never say out loud — the real reason, "
    "the private calculation, the thing they are keeping back. This is written "
    "to their own memory and may be read by nobody else.\n"
    "- 'why': half a line, THEIR voice, said aloud at the table if asked. What "
    "moved them — never a summary of the motion.\n"
    "  NEVER REACH FOR A PROVERB. A maxim is what a man says INSTEAD of a "
    "reason, and it is the failure this instruction exists to prevent: four "
    "councillors polled separately will each produce the same handsome saying "
    "about walls and houses unless they are made to think. Name the particular "
    "thing THIS one weighed — their own barns, their own men, the road past "
    "their land, the brother-in-law it ruins, the winter they remember. If the "
    "line would fit any other soul at the table, it is the wrong line.\n"
    "- 'cast': exactly one of 'for', 'against', 'abstain', matching the "
    "position argued in 'note' and 'why' above (voting 'for' supports passing "
    "the question as stated; voting 'against' opposes passing it).\n\n"
    "Output the raw JSON block directly and immediately. No preamble, no "
    "reasoning, no <|think|> tags. Begin with the opening brace, matching:\n"
    "{\"note\": \"<one private sentence>\", \"why\": \"<half a line>\", "
    "\"cast\": \"for\"|\"against\"|\"abstain\"}\n"
)


def _docket_table_facts(conn, kind, args):
    """The one fixed fact the whole table knows about a docket motion (matters
    epic P3). Fact, not directive - the poll head's own law does the rest.
    Empty when a value is missing. The stakes counts come from the SAME reader
    the councillors' own votes use (matters.stakes_raw)."""
    if kind in ("inquire", "close_inquiry"):
        # CASES C5a: one fixed fact, no stakes (an inquiry names no beneficiary)
        label = args.get("case_label") or ""
        if not label:
            return ""
        if kind == "inquire":
            who = args.get("officer_name") or ""
            return (f"The inquiry into {label}: " + (who + " would be sent to look into it."
                                                     if who else "an officer would be sent to look into it."))
        return (f"The inquiry into {label} would be closed with no fault found; "
                "the deed stays on record, but no one is charged.")
    if kind in ("search_suspect", "watch_suspect", "read_letters_suspect"):
        # crime-flow E1: an order on a soul in question, as data: who goes, on whom, how long.
        # The table is told nothing of guilt.
        label = args.get("case_label") or ""
        off = args.get("officer_name") or ""
        whom = args.get("target_name") if kind == "search_suspect" else args.get("watched_name")
        if not label or not off or not whom:
            return ""
        if kind == "search_suspect":
            return (f"The inquiry into {label}: {off} would search the chamber of {whom}; "
                    "what is found goes into the case.")
        from db import officer_missions as _om_tf
        mk = "watch" if kind == "watch_suspect" else "read_letters"
        days = int(_om_tf.MISSION_KINDS[mk]["days"])
        if kind == "watch_suspect":
            return f"The inquiry into {label}: {off} would keep a watch on {whom} for {days} days."
        return (f"The inquiry into {label}: {off} would have the letters of {whom} "
                f"copied to the lord for {days} days.")
    if kind == "charge_suspect":
        # deeds book P6: the lord would charge a soul he has settled on. One fixed
        # fact line: who, with what. The table is told nothing of guilt.
        who = args.get("accused_name") or ""
        what = args.get("case_label") or ""
        if not who or not what:
            return ""
        return ("The charge to be laid: " + what + ", against " + who + ". "
                "The inquiry has named no one until now.")
    if kind in ("press_case", "pardon_case"):
        matter = args.get("matter") or ""
        name = args.get("doer_name") if kind == "press_case" else args.get("name")
        name = name or args.get("doer_name") or args.get("name") or ""
        if not matter or not name:
            return ""
        line = "The charge laid: " + matter + ", against " + name + "."
        try:
            from db import matters
            # crime-flow A1.1: the table's line is what the LORD knows
            # (stakes_known), never the hidden beneficiaries stakes_raw reads
            raw = matters.bound_stakes(matters.stakes_known(
                conn, matters.player_id(conn), "press_case", args))
            n_for = len([s for s in raw if s["side"] == "for"])
            n_against = len([s for s in raw if s["side"] == "against"])
            if n_for or n_against:
                line += (" " + str(n_for) + " known to want it pressed, "
                         + str(n_against) + " known to stand against it.")
        except Exception as exc:
            print(f"[council] charge stakes skipped: {exc}")
        if kind == "press_case":
            # what carrying it will do - the court, its day, the summoned and
            # their standing (bug inbox 10-30), so no voice at the table can
            # argue for a moot or a witness the motion does not carry
            try:
                from db import matters
                eff = matters.press_effect(conn, matters.player_id(conn),
                                           {"kind": kind, "args": args})
                el = matters.press_effect_line(eff)
                if el:
                    line += " " + el
            except Exception as exc:
                print(f"[council] the charge's court skipped: {exc}")
            # cases C5h (plan 10m 2): what bears the charge out, from what the lord holds, and
            # what binding a man over costs him and his kin
            try:
                import dialogue_dynamic_ext as ddx
                from db import justice_engine as je, matters
                _d, _did, _acc, _case = matters._press_target(conn, args)
                _stub = _case or {"id": "", "deed_id": _did or "", "detail_obj": {}}
                pl = je.proof_line(conn, matters.player_id(conn), _stub, args.get("doer_id") or _acc or "")
                if pl:
                    line += " " + pl
                line += " " + ddx.DYN_TABLE_PRESS_COST
            except Exception as exc:
                print(f"[council] the charge's proof skipped: {exc}")
        return line
    if kind == "release_sentence":
        name = args.get("name") or ""
        if not name:
            return ""
        from db import matters
        sv = matters.sentence_served(conn, args.get("cid") or "")
        if sv and sv.get("term"):
            return (name + " has served " + str(sv["served"]) + " of "
                    + str(sv["term"]) + " days.")
        if sv and sv.get("until"):
            return name + " is held until " + sv["until"] + "."
        return ""
    if kind == "answer_instrument":
        frm = args.get("from_name") or ""
        if not frm:
            return ""
        line = "The letter is from " + frm + "."
        try:
            from db import diplomacy
            for p in diplomacy.pending_for(conn, matters_pid(conn),
                                           known_only=True):
                if p["inst_id"] == args.get("iid") and p.get("line"):
                    line += " " + str(p["line"])
                    break
        except Exception as exc:
            print(f"[council] letter summary skipped: {exc}")
        return line
    if kind == "answer_petition":
        name = args.get("name") or ""
        if not name:
            return ""
        return "The petitioner is " + name + ", " + (args.get("role") or "of your household") + "."
    if kind == "settle_feud":
        # matters epic P6b (Opus text, verbatim)
        name = args.get("name") or ""
        if not name:
            return ""
        return name + " bears the lord a grudge."
    if kind == "post_handoff":
        return handoff_framing(conn, args)
    if kind == "succession_clause":
        # matters epic P6b (Opus text, verbatim); n = the lord's living trueborn
        # children, the child himself excepted
        name = args.get("name") or ""
        if not name:
            return ""
        from db import matters
        n = len(matters.succession_siblings(
            conn, matters.player_id(conn), args.get("cid") or ""))
        return (name + " is legitimised; " + str(n) + " trueborn sibling"
                + ("" if n == 1 else "s") + " stand in the succession.")
    if kind in ("war_counsel", "town_relief", "order_inspection"):
        return {"war_counsel": f"Strategic counsel: weighing war readiness against {args.get('foe_name') or 'the threat'}.",
                "town_relief": f"Town relief: {args.get('place_name') or 'a failing town'} suffers {(args.get('reason') or 'hardship').replace('_', ' ')}.",
                "order_inspection": f"County inspection: dispatching the {args.get('office') or 'chancellor'} to inspect {args.get('county_name') or 'an outlying county'}."}[kind]
    return ""


def handoff_framing(conn, args):
    """C6 (c6_opus_text.md section 4, pasted EXACTLY): the one fixed fact the table
    knows when a filled post is offered to another soul. The outgoing holder
    who sits at this table speaks for himself - the councillors' own divisions
    decide; no referee. Empty when the handoff is gone."""
    try:
        from db import household_roles
        h = household_roles.get_handoff(conn, (args or {}).get("handoff_id") or "")
        if not h:
            return ""
        from db import matters
        pid = matters.player_id(conn)
        out_cid, in_cid = h.get("outgoing_cid") or "", h.get("incoming_cid") or ""
        shown = matters._label_of
        outgoing_shown, incoming_shown = shown(conn, pid, out_cid), shown(conn, pid, in_cid)
        label = str((h.get("post_detail") or {}).get("label") or "the post").strip()
        post_words = "the " + label[:1].lower() + label[1:] if label != "the post" else label
        defence_words = ""
        rows = conn.execute("MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')",
                            {"c": out_cid})
        if rows.has_next() and rows.get_next()[0] == pid:
            refl = "himself"
            try:
                from db import knights_make
                refl = knights_make._pronouns(conn, out_cid)[3] or refl
            except Exception:
                pass
            defence_words = f" {outgoing_shown} sits among you and may speak for {refl}."
        return (f"The lord would put {incoming_shown} in {outgoing_shown}'s place as "
                f"{post_words}. Weigh it at the table as yourselves: {outgoing_shown}'s "
                f"service, skill and friendships against {incoming_shown}'s fitness, and "
                f"the lord's will.{defence_words}")
    except Exception as exc:
        print(f"[council] handoff framing skipped: {exc}")
        return ""


def matters_pid(conn):
    from db import matters
    return matters.player_id(conn)


FISCAL_TABLE_KINDS = frozenset({
    "start_work", "take_loan", "set_tax", "set_policy", "tallage",
    "audit", "pay_geld", "repay_loan", "buy_cargo",
})


def table_facts(conn, spec):
    """One fixed fact line the WHOLE table knows before a division on a cause
    of war, fiscal business, docket matter, prisoner fate, or knights: a fact,
    not a directive — nothing soul-specific enters the shared head. Empty for
    motions with no fixed table fact."""
    try:
        kind = (spec or {}).get("kind")
        if kind in FISCAL_TABLE_KINDS:
            from db import finance_facts as _ff
            fn = getattr(_ff, "fiscal_table_fact", None)
            if callable(fn):
                pid = matters_pid(conn)
                return str(fn(conn, pid, spec) or "")
            return ""
        if kind == "prisoner_fate":
            # The dungeon (2.4, D5): who he is, why held, his kin, the fate's
            # faith gate - one fixed fact line, orchestrator-reviewed.
            from db import dungeon
            return dungeon.table_facts(conn, (spec or {}).get("args") or {})
        if kind in ("press_case", "pardon_case", "release_sentence",
                    "inquire", "close_inquiry", "charge_suspect", "answer_instrument", "answer_petition",
                    "search_suspect", "watch_suspect", "read_letters_suspect",
                    "settle_feud",
                    "succession_clause", "post_handoff",
                    "war_counsel", "town_relief", "order_inspection"):
            return _docket_table_facts(conn, kind, (spec or {}).get("args") or {})
        from db import matters as _mt_tf
        if kind in getattr(_mt_tf, "FEUDAL_MOTION_KINDS", ()):
            return str(_mt_tf.feudal_table_fact(conn, kind, (spec or {}).get("args") or {}) or "")
        if kind == "raise_retinue":
            from db import knights
            from db import lieges
            pid = knights.player_id(conn)
            top = lieges.top_title(conn, pid) if pid else None
            if not top:
                return ""
            ros = [k for k in knights.roster(conn, top) if k["duty"] != "captive"]
            return (f"The hall keeps {len(ros)} household "
                    f"knight{'' if len(ros) == 1 else 's'}.")
        if kind not in ("press_claim", "press_independence"):
            return ""
        args = (spec or {}).get("args") or spec or {}
        def_top = args.get("def_top")
        if not def_top:
            return ""
        from db import war_engine as we
        _pid, atk, _k = we._player_war_title(conn)
        if not atk:
            return ""
        ratio = we.perceived_ratio(conn, atk, def_top)
        pre = "The marshal's count, laid on the table: "
        if ratio is None:
            return "The marshal cannot count their banners."
        if ratio < 0.5:
            return pre + "we are likely to lose."
        if ratio < 0.8:
            return pre + "their banners outnumber ours."
        if ratio < 1.5:
            return pre + "an even match of banners, ours against theirs."
        return pre + "our banners far outnumber theirs."
    except Exception:
        return ""


def poll_head(motion, chair_name, mover_name, history_lines, lord_stance="",
              now=None, facts=""):
    """The shared, byte-identical head of every call in one poll.

    Everything here is the same for all ten councillors, so it is prefilled
    once and reused. Nothing soul-specific may enter this string — a single
    differing character moves the divergence point to the top and the whole
    poll pays full prefill.
    """
    # Stamped (db/when.py) — absolute clocks, so the head is still one fixed
    # string for the whole poll: the transcript is snapshot once by the caller.
    transcript = _when.render_transcript((history_lines or [])[-14:], now=now)
    head = (
        POLL_SYSTEM_HEAD
        + "\n--- THE QUESTION BEFORE THE TABLE ---\n"
        + f"Moved by {mover_name or chair_name}. "
        + f"{chair_name} has called the division.\n"
        + f"\"{motion}\"\n"
    )
    if lord_stance:
        head += (f"\nTheir lord has made his own view plain: {lord_stance}\n")
    if facts:
        head += f"\n--- WHAT THE TABLE KNOWS ---\n{facts}\n"
    if transcript:
        head += f"\n--- THE DEBATE ---\n{transcript}"
    return head


_DIV_RING_LOCK = threading.Lock()
_DIV_RING_SEQ = [0]
_FORCED_MARKER = "--- YOUR COMMITTED VOTE ---"


def _forced_cast_block(forced_cast, forced_reason=""):
    """Per-soul tail constraint when a councillor's vote is already bound by a
    stake, plot bloc, or blackmail coercion. Lives in the voter tail (never the
    shared head) so the soul explains their actual vote in their own voice
    rather than having `cast` silently flipped after `why` was written."""
    fc = str(forced_cast or "").strip().lower()
    if fc not in _LEGAL:
        return ""
    reason = str(forced_reason or "").strip().rstrip(".")
    return (
        f"\n{_FORCED_MARKER}\n"
        f"Your hand is already bound to vote '{fc}' on this question"
        + (f" because {reason}." if reason else ".")
        + f" Explain this '{fc}' vote in your own voice in 'why', set down "
          f"your honest private thought in 'note', and emit '\"cast\": \"{fc}\"'.\n"
    )


def _infer_voter_name(tail):
    for line in str(tail or "").splitlines():
        s = line.strip()
        if s.startswith("You are "):
            return s[8:].split(",", 1)[0].strip()
    return ""


def _dump_division_prompt(client, system_text, user_text, raw_reply,
                          voter_id="", voter_name="", forced_cast=None):
    """Best-effort forensic dump of poll_one prompts and raw replies into the
    shared prompt_ring directory (`prompt_div_*.txt` — matched by bug_report's
    `prompt_*.txt` glob without colliding with dialogue's `prompt_0..15.txt`).
    Safe no-op on preview clients or any I/O failure."""
    if client is None or getattr(client, "_is_fake_preview", False):
        return
    try:
        base_dir = (os.environ.get("SOVEREIGN_PROMPT_LOG_DIR")
                    or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        ring_dir = os.path.join(base_dir, "prompt_ring")
        os.makedirs(ring_dir, exist_ok=True)
        with _DIV_RING_LOCK:
            slot = _DIV_RING_SEQ[0] % 16
            _DIV_RING_SEQ[0] += 1
        path = os.path.join(ring_dir, f"prompt_div_{slot}.txt")
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        vname = voter_name or _infer_voter_name(system_text)
        hdr = (f"[{ts}] kind=division cid={voter_id or ''} name={vname}"
               + (f" forced_cast={forced_cast}" if forced_cast else "") + "\n")
        body = (
            hdr
            + str(system_text or "")
            + "\n\n========== USER MESSAGE ==========\n"
            + str(user_text or "")
            + "\n\n========== RAW REPLY ==========\n"
            + str(raw_reply or "")
            + "\n"
        )
        with open(path, "w", encoding="utf-8") as rf:
            rf.write(body)
    except Exception:
        pass


POLL_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "division_vote",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "note": {"type": "string"},
                "why": {"type": "string"},
                "cast": {"type": "string", "enum": list(_LEGAL)},
            },
            "required": ["note", "why", "cast"],
            "additionalProperties": False,
        },
    },
}


def poll_one(client, head, tail, slot_id=None, timeout=30.0, *,
             forced_cast=None, forced_reason="", voter_name="", voter_id=""):
    """One councillor's vote. `head` must be the SAME string for the whole
    poll; `tail` is this soul alone (see `voter_block`).

    `forced_cast` ('for'|'against'|'abstain'|None) + `forced_reason`: when the
    caller already knows this soul's hand is bound (stake/blackmail/plot bloc),
    pass it BEFORE polling so the constraint rides in `tail` and the voter
    explains their actual vote in their own voice instead of flipping `cast`
    after `why` was generated."""
    _fc = str(forced_cast or "").strip().lower()
    if _fc not in _LEGAL:
        _fc = None
    _tail = str(tail or "")
    if _fc and _FORCED_MARKER not in _tail:
        _tail += _forced_cast_block(_fc, forced_reason)
    elif not _fc and voter_id and _LEAN_REMINDER_TAG not in _tail and (_rem := voter_lean_reminder(voter_id)):
        _tail += f"\n{_rem}\n"
    sys_msg = str(head or "") + _tail
    usr_msg = ("You are this person. The chair is waiting. "
               "Declare. Output the JSON, beginning with the "
               "opening curly brace.")
    extra = {"thinking_budget_tokens": 0}
    if slot_id is not None:
        extra["id_slot"] = slot_id
    # Bug 222804: a custom-worded question ("say yay") made voters emit a cast
    # outside the legal three, which read as silence. The cast is now an enum in
    # a json_schema (keys in the note -> why -> cast order the prompt relies on).
    # No yay/nay mapping: the grammar makes the three words the only words.
    def _create(fmt):
        return client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": sys_msg},
                      {"role": "user", "content": usr_msg}],
            response_format=fmt,
            # Tuned to 0.55 (down from 0.75) with frequency_penalty=0.4: steady
            # enough to prevent polarity flips alongside note->why->cast ordering,
            # while still varying wording across councillors sharing the same head.
            temperature=0.55,
            frequency_penalty=0.4,
            timeout=timeout,
            max_tokens=220,
            extra_body=extra,
        )

    try:
        resp = _create(POLL_RESPONSE_FORMAT)
    except Exception as exc:
        _st = getattr(exc, "status_code", None)
        if "Timeout" in type(exc).__name__ or "Connection" in type(exc).__name__ \
                or (_st is not None and _st != 400):
            raise
        print(f"[division] grammar refused ({exc}); json_object instead")
        resp = _create({"type": "json_object"})
    raw = resp.choices[0].message.content or ""
    reasoning = getattr(resp.choices[0].message, "reasoning_content", "") or ""
    combined = f"{reasoning}\n{raw}".strip()
    _dump_division_prompt(client, sys_msg, usr_msg, combined,
                          voter_id=voter_id, voter_name=voter_name,
                          forced_cast=_fc)
    from llm_util import extract_json_block
    try:
        got = json.loads(extract_json_block(combined) or "{}")
    except Exception as exc:
        print(f"[division] a voice was unreadable: {exc}")
        return None
    if not isinstance(got, dict):
        return None
    cast = str(got.get("cast") or "").strip().lower()
    if _fc:
        cast = _fc
    elif cast not in _LEGAL:
        return None
    return {"cast": cast,
            "why": str(got.get("why") or "").strip(),
            "note": str(got.get("note") or "").strip()}


# SOUND OUT THE TABLE (bug 222804, user 11-21): the lord asks a question and the
# answers come in - no vote, no tally, no effect. The prompt text is the
# orchestrator's; the call is built around it here.
_SOUND_BODY = (
    "You are voicing ONE member of a lord's council in 1066. The lord has put "
    "no motion: he has asked the table a question to learn its mind, and each "
    "councillor answers him in turn. Nothing is voted and nothing is decided by "
    "these answers - but they are said aloud before the whole board, and "
    "everyone at it will remember who said what.\n\n"
    "HOW THIS SOUL ANSWERS:\n"
    "- The question the lord actually asked, not a neighbouring one. If he "
    "asked whether a thing is possible, they say whether they think it is "
    "possible, and why.\n"
    "- From their office first, then their interests and loyalties, then what "
    "has been said at the table below. A steward thinks of the silver, a "
    "marshal of the spears, a priest of the faith.\n"
    "- Their temperament decides how they say it, not whether they have a "
    "view: a timid soul may hedge and still mean it; a proud one may say more "
    "than is wise. A soul with something to hide does not volunteer it.\n"
    "- If they truly have no view, or the question touches what they dare not "
    "speak of, they may say so - in their own way.\n"
    "- NEVER REACH FOR A PROVERB. Name the particular thing THIS one weighs - "
    "their own people, their own office, what they saw, what it would cost "
    "them. If the answer would fit any other soul at the table, it is the "
    "wrong answer.\n"
    "- One or two sentences, spoken aloud to the lord. No stage directions, no "
    "asterisks, no narration, and never their own name as a speaker label.\n")
SOUND_LEGAL_LEANS = ("for", "against", "unknown")
_SOUND_JSON_TAIL = ("\nOutput the raw JSON block directly and immediately. No preamble, no "
                    "reasoning, no <|think|> tags. Begin with the opening brace, matching:\n")
SOUND_SYSTEM_HEAD = (_SOUND_BODY
    + "- Set 'lean' to 'for' or 'against' only when this spoken answer takes a clear stance on "
      "the active matter or motion; use 'unknown' when hedging, evading, or answering off-matter.\n"
    + _SOUND_JSON_TAIL + "{\"line\": \"<what they say>\", \"lean\": \"for\"|\"against\"|\"unknown\"}\n")
SOUND_FREE_SYSTEM_HEAD = _SOUND_BODY + _SOUND_JSON_TAIL + "{\"line\": \"<what they say>\"}\n"
SOUND_VOTER_TAIL = (
    "* If you have already spoken on this matter at this sitting, you answer "
    "as the same person who said it: change your mind only if something said "
    "at the table since has truly moved you - and then you say what did.")
# What THIS voter said earlier this sitting on this matter (their sound-out
# answers and earlier votes), put in their division tail and their sound-out tail.
DYN_VOTE_SAID_EARLIER = (
    "--- WHAT YOU HAVE ALREADY SAID ON THIS MATTER, THIS SITTING ---\n"
    "You said these things before the whole table, and they remember it. You "
    "are the same person now: if you go against your own words, it is because "
    "something said since has truly changed your mind, and you would say what.")


def _sound_fmt(free=False):
    props = {"line": {"type": "string"}}
    if not free:
        props["lean"] = {"type": "string", "enum": list(SOUND_LEGAL_LEANS)}
    return {"type": "json_schema", "json_schema": {
        "name": "sound_out_free" if free else "sound_out", "strict": True,
        "schema": {"type": "object", "properties": props,
                   "required": list(props), "additionalProperties": False}}}


SOUND_RESPONSE_FORMAT = _sound_fmt(False)
SOUND_FREE_RESPONSE_FORMAT = _sound_fmt(True)


def said_earlier_block(said):
    """The per-voter tail of what this soul already said on this matter this
    sitting (a list of lines, oldest first). '' when they have said nothing."""
    lines = [str(x).strip() for x in (said or []) if str(x or "").strip()]
    if not lines:
        return ""
    return "\n" + DYN_VOTE_SAID_EARLIER + "\n" + "\n".join(f"- {x}" for x in lines) + "\n"


def sound_head(question, chair_name, history_lines, now=None, facts="", free=False):
    """The shared head of every call in one sounding (byte-identical across
    voters, like poll_head)."""
    transcript = _when.render_transcript((history_lines or [])[-14:], now=now)
    head = ((SOUND_FREE_SYSTEM_HEAD if free else SOUND_SYSTEM_HEAD)
            + "\n--- THE LORD ASKS THE TABLE ---\n"
            + f"\"{question}\"\n")
    if facts:
        head += f"\n--- WHAT THE TABLE KNOWS ---\n{facts}\n"
    if transcript:
        head += f"\n--- THE DEBATE ---\n{transcript}"
    return head


def sound_one(client, head, tail, slot_id=None, timeout=30.0, *,
              voter_name="", voter_id="", free=False):
    """One councillor's answer to the lord's question: {'line': str, 'lean'?: str}
    or None. `tail` is voter_block (+ said-earlier) for this soul alone."""
    sys_msg = str(head or "") + str(tail or "") + "\n" + SOUND_VOTER_TAIL
    usr_msg = ("You are this person. Your lord has asked the table. Answer in "
               "your own voice. Output the JSON, beginning with the opening "
               "curly brace.")
    extra = {"thinking_budget_tokens": 0}
    if slot_id is not None:
        extra["id_slot"] = slot_id

    def _create(fmt):
        return client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": sys_msg},
                      {"role": "user", "content": usr_msg}],
            response_format=fmt, temperature=0.7, frequency_penalty=0.4,
            timeout=timeout, max_tokens=160, extra_body=extra)

    try:
        resp = _create(SOUND_FREE_RESPONSE_FORMAT if free else SOUND_RESPONSE_FORMAT)
    except Exception as exc:
        _st = getattr(exc, "status_code", None)
        if "Timeout" in type(exc).__name__ or "Connection" in type(exc).__name__ \
                or (_st is not None and _st != 400):
            raise
        resp = _create({"type": "json_object"})
    raw = resp.choices[0].message.content or ""
    combined = f"{getattr(resp.choices[0].message, 'reasoning_content', '') or ''}\n{raw}".strip()
    _dump_division_prompt(client, sys_msg, usr_msg, combined, voter_id=voter_id, voter_name=voter_name)
    from llm_util import extract_json_block
    try:
        got = json.loads(extract_json_block(combined) or "{}")
    except Exception as exc:
        print(f"[sound] a voice was unreadable: {exc}")
        return None
    line = str((got or {}).get("line") or "").strip() if isinstance(got, dict) else ""
    if not line:
        return None
    lean = str(got.get("lean") or "").strip().lower()
    return {"line": line} if free else {"line": line, "lean": lean if lean in SOUND_LEGAL_LEANS else "unknown"}


_LEAN_REMINDER_TAG = "persuaded you otherwise."
_KNOWN_STAKES = {}


def _motion_subject_id(conn, spec, seated=(), title_id="", pid=None):
    args = (spec or {}).get("args") or {}
    for k in ("cid", "doer_id", "accused_id", "target_id", "prisoner_id", "watched_id", "incoming_cid"):
        if args.get(k): return str(args[k])
    return next(iter(subject_hands_down(conn, spec, seated, title_id, pid)), "") if (spec or {}).get("kind") == "dismiss_officer" else ""

def _voter_state_cues(n, conn=None, mover_id=None, subject_id=None, lord_id=None, day_ord=None):
    """Compact per-voter cues (<= 1 sentence each): recent break, esteem, excommunicated lord."""
    c, cid = conn, (n or {}).get("id")
    if c is None or not cid: return []
    mover, subj, lord = str(mover_id or ""), str(subject_id or ""), str(lord_id or "")
    out, clauses = [], []
    try:
        from db import affect
        if affect.recently_broken(c, cid, day_ord=day_ord):
            out.append("You broke under strain within the last two days and are still visibly shaken, inclining you to falter or abstain rather than force a sharp fight.")
    except Exception: pass
    try:
        from db import virtues
        seen = set()
        for tgt, lbl in ((mover, "who moved this"), (subj, "at the heart of this motion")):
            if not tgt or tgt == cid or tgt in seen: continue
            seen.add(tgt)
            er = virtues.esteem_row(c, cid, tgt)
            if er.get("reproach") or er.get("admires"):
                nr = c.execute("MATCH (x:Character {id: $x}) RETURN x.name", {"x": tgt})
                tname = (nr.get_next()[0] if nr.has_next() else "") or "them"
                clauses.append(f"you nurse bitter envy toward {tname} ({lbl}) and are tempted to undercut their standing" if er.get("reproach") else f"you deeply admire {tname} ({lbl}) and incline kindly toward their cause")
                break
    except Exception: pass
    try:
        if lord and lord != cid:
            from db import outfit_store, religion, religion_catalog as _rc, religion_mechanics as _rm
            if outfit_store.has_column(c, "Character", "excommunicated"):
                lr = c.execute("MATCH (x:Character {id: $l}) RETURN coalesce(x.excommunicated, false)", {"l": lord})
                if lr.has_next() and bool(lr.get_next()[0]):
                    vr = c.execute("MATCH (x:Character {id: $v}) RETURN coalesce(x.piety, 0), coalesce(x.visible_traits, []), coalesce(x.values, []), coalesce(x.roles, [])", {"v": cid})
                    piety, vis, vals, roles = vr.get_next() if vr.has_next() else (0, [], [], [])
                    vis_s, val_s = set(vis or ()) | set(n.get("visible_traits") or ()), set(vals or ())
                    vf, lf = religion.religion_of(c, cid)[0], religion.religion_of(c, lord)[0]
                    same_f = (not vf or not lf) or (_rc.resolve_id(vf) == _rc.resolve_id(lf))
                    is_clergy = bool((vf and _rm.is_faith_clergy(c, cid, vf)) or any(w in " ".join(str(r).lower() for r in (roles or ())) for w in ("chaplain", "priest", "bishop", "abbot", "prior", "monk", "nun", "cleric")))
                    if same_f and "Cynical" not in vis_s and (is_clergy or "Zealous" in (vis_s | val_s) or int(piety or 0) >= 55):
                        clauses.append("your lord stands excommunicated from your faith, weighing heavily on your conscience against his wishes")
    except Exception: pass
    if clauses:
        s = clauses[0] if len(clauses) == 1 else f"{clauses[0]}; moreover, {clauses[1]}"
        out.append(s[0].upper() + s[1:] + ".")
    return out


def voter_lean_reminder(cid, matter_id=None, known_stakes=None):
    """At most 1 compact sentence reminding a voter of their expressed or known stake lean."""
    if not cid:
        return ""
    try:
        import parley_session as _ps_lr
        exp = (_ps_lr.expressed_leans_for(matter_id) or {}).get(str(cid)) or {}
        if exp.get("lean") in ("for", "against"):
            return (f"Earlier in this sitting you declared aloud that you lean {exp['lean']} "
                    f"this matter; weigh that spoken stance unless later argument has genuinely {_LEAN_REMINDER_TAG}")
    except Exception:
        pass
    st = ((_KNOWN_STAKES if known_stakes is None else (known_stakes or {})).get(str(cid)) or {})
    side = st.get("lean") or st.get("side")
    return (f"Going into this sitting your known stake inclined you {side} this matter, "
            f"unless the debate above has genuinely {_LEAN_REMINDER_TAG}") if side in ("for", "against") else ""


def voter_block(n, dossier="", *, forced_cast=None, forced_reason="", matter_id=None, known_stakes=None,
                conn=None, mover_id=None, subject_id=None, lord_id=None, day_ord=None):
    """The tail: this one soul, as fully as we can put them.

    `dossier` is whatever the caller can assemble — the same prose the dialogue
    prompt builds. Everything here is per-soul BY DESIGN and must never migrate
    into the head.
    """
    traits = ", ".join(n.get("visible_traits") or []) or "nothing marked"
    hidden = ", ".join(n.get("hidden_traits") or []) or "none"
    goals = "; ".join(n.get("goals") or []) or "no stated ambition"
    out = (
        "\n--- YOU ---\n"
        f"You are {n.get('name') or 'someone'}, "
        f"{n.get('role_desc') or 'of the household'}, aged {n.get('age') or '?'}.\n"
        f"How you seem: {traits}\n"
        f"What you do not show: {hidden}\n"
        f"What you want: {goals}\n"
    )
    if n.get("personality_description"):
        out += f"Who you are: {n['personality_description']}\n"
    # EVERY secret, not the first — a soul keeps a list now (db/secret_store.py).
    _sec = _secrets.joined(n.get("secret"))
    if _sec:
        out += f"What you keep hidden: {_sec}\n"
    if n.get("religion"):
        out += f"Your faith: {n['religion']}\n"
    # The voice is what stops nine souls sounding like one narrator with nine
    # names — the same reason the dialogue prompt carries it.
    if n.get("voice_profile"):
        out += f"How you speak: {n['voice_profile']}\n"
    if dossier:
        out += f"\n{dossier}\n"
    for _cue in _voter_state_cues(n, conn=conn, mover_id=mover_id, subject_id=subject_id, lord_id=lord_id, day_ord=day_ord):
        out += f"\n{_cue}\n"
    if forced_cast:
        out += _forced_cast_block(forced_cast, forced_reason)
    elif _rem := voter_lean_reminder(n.get("id"), matter_id=matter_id, known_stakes=known_stakes):
        out += f"\n{_rem}\n"
    return out


# The chair puts the question (propose_motion), system message. No slots.
FORMULATE_MOTION_SYS = (
    "You are the Narrative Director for a historically grounded medieval "
    "court simulator set in 1066. The chair of a lord's council must put a "
    "QUESTION to the table — one concrete proposal the councillors can "
    "answer with a yes or a no.\n\n"
    "RULES FOR THE QUESTION:\n"
    "- ONE sentence, under 25 words, in the chair's own plain voice.\n"
    "- It must propose a specific COURSE OF ACTION, not restate the "
    "problem and not ask an open question.\n"
    "- It must be something a lord's council in 1066 could actually decide: "
    "men, money, land, law, the church, a marriage, a road, a wall.\n"
    "- When you are told what carrying it will do, the question proposes "
    "that and only that: the same court, the same day, the same souls "
    "called, nothing added.\n"
    "- Never propose something already settled.\n"
    "- No preamble, no quotation marks, no 'I move that' — just the "
    "proposal itself.\n\n"
    "Output raw JSON only, no reasoning, no <|think|> tags, matching:\n"
    "{\"motion\": \"<the question>\"}"
)

# The chair's opening words (open_sitting), system message. No slots.
OPEN_SITTING_SYS = (
    "You are the Narrative Director for a historically grounded medieval "
    "court simulator set in 1066. The chair of a lord's council has just "
    "called the sitting to order, and now speaks its first words: to the "
    "lord and the table, naming the matter before them.\n\n"
    "RULES FOR THE WORDS:\n"
    "- One to three short sentences, spoken aloud, in the chair's own voice "
    "as described.\n"
    "- Address the lord as the honorific given. Name the matter plainly, as "
    "this person would put it.\n"
    "- Propose nothing yet and call no vote: the table will talk it over "
    "first.\n"
    "- Speech only: no stage directions, no asterisks, no quotation marks, "
    "no name label.\n\n"
    "Output raw JSON only, no reasoning, no <|think|> tags, matching:\n"
    "{\"said\": \"<the chair's words>\"}"
)


def _resolve_effect_facts(conn, spec):
    """Resolve plain-English effect facts for any structured spec, preferring
    matters.effect_summary(conn, spec) and falling back to press_effect_line."""
    if conn is None or not (isinstance(spec, dict) and spec.get("kind")):
        return ""
    try:
        from db import matters
        fn = getattr(matters, "effect_summary", None)
        if callable(fn):
            out = str(fn(conn, spec) or "").strip()
            if out:
                return out
        if spec.get("kind") == "press_case":
            return str(matters.press_effect_line(
                matters.press_effect(conn, matters.player_id(conn), spec)) or "").strip()
    except Exception as exc:
        print(f"[council] effect facts unread for motion: {exc}")
    return ""


def propose_motion(client, chair_name, matter_line, history_lines=None,
                   decided=(), slot_id=None, *, effect_facts="",
                   spec=None, conn=None, chair_voice="", chair_who=""):
    """THE CHAIR PUTS THE QUESTION — in their own voice, zero drift.

    When `spec` is structured (non-None dict with 'kind'), we resolve
    `effect_facts` via `matters.effect_summary(conn, spec)` if not already
    supplied, include the chair's voice context if given, and DO NOT feed
    unrelated tangent chat turns (`history_lines`) into the prompt — binding
    the chair's phrasing strictly to that exact order. Recent chat history is
    passed ONLY for custom / free advisory topics (`spec is None`).
    """
    prior = "; ".join(str(d) for d in (decided or []))[:400]
    structured = isinstance(spec, dict) and bool(spec.get("kind"))
    eff = effect_facts or ""
    if structured and not str(eff).strip() and conn is not None:
        eff = _resolve_effect_facts(conn, spec)
    transcript = ("" if structured
                  else _when.render_transcript((history_lines or [])[-8:]))
    system_prompt = FORMULATE_MOTION_SYS
    voice_lines = ""
    if chair_who:
        voice_lines += f"Who the chair is: {chair_who}\n"
    if chair_voice:
        voice_lines += f"How the chair speaks: {chair_voice}\n"
    bound_line = (
        "Frame the question in the chair's own voice strictly bound to this "
        "exact matter and effect; introduce no other subject, person, or term.\n"
        if structured else ""
    )
    user_prompt = (
        f"The chair is {chair_name}. The matter before the council is: "
        f"{matter_line or 'the ordinary business of the county'}\n"
        + voice_lines
        + (f"What carrying it will do, and all it will do: {eff}\n"
           if eff else "")
        + bound_line
        + (f"Already settled this sitting: {prior}\n" if prior else "")
        + (f"The talk so far:\n{transcript}\n" if transcript else "")
        + "Put the question. Output the JSON, beginning with the opening brace."
    )
    extra = {"thinking_budget_tokens": 0}
    if slot_id is not None:
        extra["id_slot"] = slot_id
    resp = client.chat.completions.create(
        model="default",
        messages=[{"role": "system", "content": system_prompt},
                  {"role": "user", "content": user_prompt}],
        response_format={"type": "json_object"},
        temperature=0.6, timeout=25.0, max_tokens=160, extra_body=extra)
    raw = resp.choices[0].message.content or ""
    reasoning = getattr(resp.choices[0].message, "reasoning_content", "") or ""
    from llm_util import extract_json_block
    try:
        got = json.loads(extract_json_block(
            f"{reasoning}\n{raw}".strip()) or "{}")
        text = str((got or {}).get("motion") or "").strip().strip('"')
    except Exception as exc:
        print(f"[council] the chair could not phrase it: {exc}")
        return ""
    # A model that answers with a paragraph has not written a motion.
    return text if 0 < len(text) <= 240 else ""


def open_sitting(client, chair, matter_line, honorific="my lord", slot_id=None, briefing=""):
    """THE CHAIR'S OPENING WORDS, in his own voice (user, 2026-11-03: the
    actual chair opens in a model-written line; no canned voice text).

    `chair` is {name, voice_profile?, personality_description?}. The stage
    beat ("*X calls the council to order...*") stays the narrator's
    (opening_words); this is only what he SAYS. One short call on the dialogue
    slot; "" on any failure or with no model, and the sitting then opens on the
    beat alone - procedure never waits on a model."""
    if client is None:
        return ""
    name = (chair or {}).get("name") or "The chair"
    voice = (chair or {}).get("voice_profile") or ""
    who = (chair or {}).get("personality_description") or ""
    brief = " ".join(str(briefing or "").split())[:320]
    system_prompt = OPEN_SITTING_SYS
    user_prompt = (
        f"The chair is {name}.\n"
        + (f"Who they are: {who}\n" if who else "")
        + (f"How they speak: {voice}\n" if voice else "")
        + f"The lord is addressed as: {honorific or 'my lord'}\n"
        + f"The matter before the council: "
          f"{matter_line or 'the ordinary business of the county'}\n"
        + (f"County works word: {brief}\n" if brief else "")
        + "Open the sitting. Output the JSON, beginning with the opening brace."
    )
    extra = {"thinking_budget_tokens": 0}
    if slot_id is not None:
        extra["id_slot"] = slot_id
    try:
        resp = client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": system_prompt},
                      {"role": "user", "content": user_prompt}],
            response_format={"type": "json_object"},
            temperature=0.7, timeout=25.0, max_tokens=160, extra_body=extra)
        raw = resp.choices[0].message.content or ""
        reasoning = getattr(resp.choices[0].message, "reasoning_content", "") or ""
        from llm_util import extract_json_block
        got = json.loads(extract_json_block(f"{reasoning}\n{raw}".strip()) or "{}")
        text = str((got or {}).get("said") or "").strip().strip('"').strip()
    except Exception as exc:
        print(f"[council] the chair's opening words failed: {exc}")
        return ""
    text = text.replace("*", "").strip()
    return text if 0 < len(text) <= 400 else ""


# ---------------------------------------------------------------------------
# THE CHAIR'S OWN TIMING — bought and paid for already.
#
# "How does the chancellor know when to call a vote?" The honest answer is that
# the bidding round has been measuring it all along: it scores every soul 0-10
# on how badly they want to speak, once a turn, and a debate that has run its
# course is one where nobody is bidding hard any more. No extra call, no "are
# we finished?" query — just a reading of numbers already on the wire.
#
# Floors first, because a chair who calls the question the moment the room goes
# quiet for a breath is worse than one who never calls it at all.
# ---------------------------------------------------------------------------

# The matter must be chewed on before anyone moves a proposal about it.
MIN_TURNS_ON_MATTER = 3
# And a motion must be argued before hands go up. No snap divisions.
MIN_TURNS_ON_MOTION = 3
# Nobody is pressing to speak any more: the argument is spent.
SPENT_BID = 5
# A hard ceiling, so a table that will not stop talking is still brought to a
# vote rather than debating until the two hours run out.
MAX_TURNS_ON_MOTION = 10
MAX_TURNS_ON_MATTER = 8


def chair_should_move_motion(turns_on_matter, top_bid, everyone_spoke):
    """Has the matter been discussed enough to propose something concrete?"""
    if turns_on_matter < MIN_TURNS_ON_MATTER:
        return False
    if turns_on_matter >= MAX_TURNS_ON_MATTER:
        return True
    return bool(top_bid < SPENT_BID or everyone_spoke)


def chair_should_divide(turns_on_motion, top_bid, everyone_spoke):
    """Has the motion been argued enough to put to the hands?"""
    if turns_on_motion < MIN_TURNS_ON_MOTION:
        return False
    if turns_on_motion >= MAX_TURNS_ON_MOTION:
        return True
    return bool(top_bid < SPENT_BID or everyone_spoke)


def top_bid_of(bids):
    """The loudest appetite in the room this round, 0 if nobody bid.

    Reads the same dict the floor strip renders, so the chair's judgement and
    the player's are formed from the identical evidence.
    """
    best = 0
    for b in (bids or {}).values():
        try:
            v = int((b or {}).get("bid") or 0)
        except (TypeError, ValueError):
            v = 0
        best = max(best, v)
    return best


def _parse(text, voters):
    """Name-keyed JSON back to cid-keyed votes, forgivingly.

    The small model answers with the name it was given, so match on that first,
    then on any single name token — 'Aldith' for 'Aldith Weaver'. A soul it did
    not mention is simply absent from the result.
    """
    from llm_util import extract_json_block
    try:
        parsed = json.loads(extract_json_block(text) or "{}")
    except Exception as exc:
        print(f"[division] unreadable answer: {exc}")
        return {}
    if not isinstance(parsed, dict):
        return {}

    # THE FIRST TOKEN IS NOT THE FIRST NAME. Names in this world carry styles
    # and particles — "Sir Godwin of Larkhold", "Lady Aldith" — so taking
    # `split()[0]` registers "Sir" and leaves "Godwin", which is what the model
    # actually answers with, matching nothing.
    #
    # Every token is registered instead, minus the styles and particles, and
    # AMBIGUITY IS FATAL: two kin sharing a surname make that surname useless,
    # and a vote recorded against the wrong brother is worse than one missing.
    _SKIP = {"sir", "lady", "lord", "the", "of", "de", "fitz", "father",
             "brother", "sister", "master", "dame", "count", "countess",
             "earl", "baron", "bishop", "abbot", "prior"}
    by_name, seen_twice = {}, set()
    for n in voters:
        nm = str(n.get("name") or "")
        if not nm:
            continue
        by_name[nm.lower()] = n["id"]
        for tok in nm.split():
            t = tok.strip().lower().strip(",.")
            if len(t) < 3 or t in _SKIP:
                continue
            if t in by_name and by_name[t] != n["id"]:
                seen_twice.add(t)
            else:
                by_name.setdefault(t, n["id"])
    for t in seen_twice:
        by_name.pop(t, None)

    out = {}
    for key, val in parsed.items():
        cid = by_name.get(str(key).strip().lower())
        if not cid or not isinstance(val, dict):
            continue
        cast = str(val.get("cast") or "").strip().lower()
        if cast not in _LEGAL:
            continue
        out[cid] = {"cast": cast, "why": str(val.get("why") or "").strip()}
    return out


def count(votes, seated, chair_id=None):
    """The count, and what it means.

    `votes` is cid -> {'cast': ...} (or cid -> 'for', the shape parley_votes
    keeps). Souls with no vote are UNRECORDED, not abstentions: the difference
    matters to the chair, who needs to know whether to ask again.
    """
    tally = {"for": 0, "against": 0, "abstain": 0}
    seated = [c for c in seated if c not in _HANDS_DOWN]     # P10: a guest off his town's walls
    for cid in seated:
        v = votes.get(cid)
        cast = (v.get("cast") if isinstance(v, dict) else v) or ""
        cast = str(cast).lower()
        if cast in tally:
            tally[cast] += 1
    unrecorded = max(0, len(seated) - sum(tally.values()))
    if tally["for"] > tally["against"]:
        standing = "carried"
    elif tally["against"] > tally["for"]:
        standing = "rejected"
    else:
        standing = "tied"
    return {"tally": tally, "standing": standing, "unrecorded": unrecorded,
            "tied": standing == "tied"}


# ---------------------------------------------------------------------------
# THE DIVISION'S CORE, WHOEVER CALLS IT (bug inbox 10-21, the council sits
# without you). The in-person routes (main.council_division_stream, the
# one-shot) and the table's own driver (db/council_absent) read the same
# roster and the same count through these two. No SSE, no session globals:
# the roster is the SEATED wherever the lord stands - the player's-room read
# found nobody to vote once he had left the hall ("Nobody sits to vote").
# ---------------------------------------------------------------------------

def division_roster(m, conn, seated, chair_id, player_id=None,
                    chair_votes=True):
    """(player, by_id, voters): the seated table's full sheets, read through
    main.fetch_characters with `scene_ids` = the seated and the chair. The
    lord never votes in his own council (on an even table he casts the
    deciding vote, main.council_casting_vote); the chair votes as a member
    (user 12-02) - `chair_votes=False` is kept only for a caller that must
    poll the table without him."""
    ids = set(seated or ()) | ({chair_id} if chair_id else set())
    player, npcs = m.fetch_characters(conn, scene_ids=ids)
    by_id = {n["id"]: n for n in npcs}
    pid = player_id or (player or {}).get("id")
    try:
        import parley_session as ps
        _tid = ""
        try:
            _ttl = m._council_title(pid)
            _tid = (_ttl or {}).get("id") or ""
        except Exception:
            pass
        _sp_dr = ps.formal_standing_spec()
        note_hands_down(conn, ps.formal_state().get("ev_id"), _sp_dr,
                        seated=sorted(seated or ()), title_id=_tid, pid=pid)
        _KNOWN_STAKES.clear()
        if _sp_dr and pid:
            from db import matters as _mt_ks
            for _sk in ((_mt_ks.card_for(conn, _sp_dr, pid, _tid) or {}).get("stakes") or ()):
                if _sk.get("cid") and _sk.get("side") in ("for", "against"):
                    _KNOWN_STAKES.setdefault(str(_sk["cid"]), {"lean": _sk["side"]})
    except Exception as exc:
        print(f"[division] the guests' hands were not read: {exc}")
    voters = [by_id[c] for c in sorted(seated or ())
              if c in by_id and c != pid and (chair_votes or c != chair_id)
              and c not in _HANDS_DOWN]
    return player, by_id, voters


# P10 (D14): the sitting's guests whose hand does not count on the question now
# before the table - a town's head votes on his own town's walls only. Noted by
# division_roster (every in-person and absent-table division reads it first) and
# by council_absent's record; count() and tally_out() leave them out. Empty for a
# sitting without guests, so every other count is exactly today's.
_HANDS_DOWN = set()


def subject_hands_down(conn, spec, seated=(), title_id="", pid=None):
    """Bug 222804: the officer a dismiss_officer motion is ABOUT does not vote
    on his own dismissal (he was voting, and was bound 'against' by a self-stake).
    Separate from council_session.guest_hands_down so that stays a pure guest
    reader; combined with it in note_hands_down and _absent_votes. Runs on an
    ad-hoc sitting too (no ev_id). Empty for any other motion."""
    if not spec or spec.get("kind") != "dismiss_officer":
        return set()
    try:
        from db import finance_engine as fe
        office = str((spec.get("args") or {}).get("office") or "steward")
        officer = _officer_cid(conn, fe, fe._load_state(conn), title_id, office,
                               seated, pid=pid)
    except Exception as exc:
        print(f"[council] the motion's subject was not read: {exc}")
        return set()
    return {officer} if officer else set()


def note_hands_down(conn, ev_id, spec, seated=(), title_id="", pid=None):
    from db import council_session as cs
    _HANDS_DOWN.clear()
    _HANDS_DOWN.update(cs.guest_hands_down(conn, ev_id, spec) if ev_id else ())
    _HANDS_DOWN.update(subject_hands_down(conn, spec, seated, title_id, pid))
    return set(_HANDS_DOWN)


def tally_out(votes, seated, chair_id, by_id, motion):
    """The count of a division and its words: count()'s result plus the
    names on each side and the chair's verdict line. `votes` is cid -> cast
    (or cid -> {'cast': ...})."""
    seated = sorted(c for c in (seated or ()) if c not in _HANDS_DOWN)
    res = count(votes, seated, chair_id=chair_id)

    def _nm(cid):
        return (by_id.get(cid) or {}).get("name") or "someone"

    def _cast(cid):
        v = votes.get(cid)
        v = v.get("cast") if isinstance(v, dict) else v
        return str(v or "").lower()

    def _side(which):
        return [_nm(c) for c in seated if _cast(c) == which]

    return dict(res, yeas=_side("for"), nays=_side("against"),
                abstained=_side("abstain"),
                verdict=verdict_words(res["standing"], res["tally"], motion))


def chair_casting(votes, chair_id):
    """THE CHAIR'S CASTING VOTE on an even table the lord is not at (user
    12-02: "If I was not there then it should be the chancellor"): his own
    cast decides it - 'carried' for, 'rejected' against; a chair who abstained
    (or gave no hand) lets the motion fall ('rejected'). Returns (standing,
    his cast or '')."""
    v = (votes or {}).get(chair_id) if chair_id else None
    v = str((v.get("cast") if isinstance(v, dict) else v) or "").lower()
    if v == "for":
        return "carried", v
    return "rejected", (v if v in ("against", "abstain") else "")


def ceremony_lines(chair_name, motion, yeas, nays, abstained, result):
    """The hands going up, said aloud.

    Mechanical on purpose — the words of a division are procedure, and
    procedure must not depend on whether a 4B model remembers it is chairing.
    """
    lines = [(chair_name,
              f"*rises.* The question before the table is this: {motion} "
              f"All those in favour — raise your hands.")]
    if yeas:
        lines.append(("", f"*{_names(yeas)} raise their hands.*"))
    else:
        lines.append(("", "*Not a hand is raised.*"))
    lines.append((chair_name, "Those against."))
    if nays:
        lines.append(("", f"*{_names(nays)} raise their hands.*"))
    else:
        lines.append(("", "*No hand is raised against.*"))
    if abstained:
        lines.append(("", f"*{_names(abstained)} keep their hands down.*"))
    lines.append((chair_name, result))
    return lines


def _names(names):
    names = [n for n in names if n]
    if not names:
        return "Nobody"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return ", ".join(names[:-1]) + f" and {names[-1]}"


def verdict_words(standing, tally, motion, overruled_by=None):
    """What the chair says when the hands come down."""
    if overruled_by:
        return (f"The table said {tally['for']} for and {tally['against']} "
                f"against — but {overruled_by} has ruled, and his word is the "
                f"end of it. The matter is settled: {motion}")
    if standing == "carried":
        return (f"{tally['for']} for, {tally['against']} against. "
                f"The motion is CARRIED.")
    if standing == "rejected":
        return (f"{tally['for']} for, {tally['against']} against. "
                f"The motion is REJECTED.")
    return (f"{tally['for']} for, {tally['against']} against. The table is "
            f"EVEN, my lord. We may hear it argued again, or you may rule.")


def casting_words(tally, standing, chair_cast):
    """The chair's procedure on an even table the lord is not at: his casting
    vote, said when the hands come down (mechanical, like verdict_words)."""
    head = f"{tally['for']} for, {tally['against']} against. The table is EVEN."
    if chair_cast in ("for", "against"):
        return (f"{head} The chair casts his vote {chair_cast}: the motion is "
                f"{'CARRIED' if standing == 'carried' else 'REJECTED'}.")
    return f"{head} The chair gives no casting hand: the motion FALLS."


# ---------------------------------------------------------------------------
# THE MONEY IN THE MOTION (finances II, D7)
#
# A motion that stands for a structured {kind, args} (a fiscal matter's, or the
# lord's queued proposal) is carried out by the ONE door the book's routes use,
# finance_sweep.apply_decision, when the table carries it or the lord decrees it.
# The chair's question is the model's; the spec is never read back out of it.
# ---------------------------------------------------------------------------
# WHOSE SEAT A MOTION BELONGS TO (matters epic): overruling the table costs the
# regard of the officer of THAT seat (it was a binary marshal-or-steward test).
# The seat keys are council_engine.SEATS'. A kind with no entry costs the
# steward's, as every overrule did before this table.
MOTION_SEAT = {
    "start_work": "steward", "abandon_work": "steward", "take_loan": "steward",
    "repay_loan": "steward", "set_tax": "steward", "set_policy": "steward",
    "tallage": "steward", "pay_geld": "steward", "audit": "steward",
    "sponsor_train": "steward", "escort_train": "steward", "ask_licence": "steward",
    "raise_retinue": "marshal", "set_drill": "marshal", "patrol_road": "marshal",
    "hunt_road": "marshal", "build_walls": "marshal", "press_claim": "marshal",
    "press_independence": "marshal",
    "prisoner_fate": "chancellor", "dismiss_officer": "chancellor",
    "answer_instrument": "chancellor", "press_case": "chancellor",
    "charge_suspect": "chancellor",
    "pardon_case": "chancellor", "release_sentence": "chancellor",
    "answer_petition": "steward",
    # matters epic P6b: a quarrel is the chancellor's to mend, the clause of a
    # legitimised child the chaplain's (the church raised him up)
    "settle_feud": "chancellor", "succession_clause": "chaplain",
    # commodities waves 2-5: the dearth's edicts are the steward's (his
    # barns, his buying); the right of wreck is a point of law, the chancellor's
    "econ_open_barn": "steward", "econ_buy_grain": "steward",
    "econ_forbid_export": "steward", "econ_assize": "steward", "econ_remit": "steward",
    "econ_claim_wreck": "chancellor", "econ_return_wreck": "chancellor",
    # C6: a filled post offered to another soul is the chancellor's to weigh
    "post_handoff": "chancellor",
    # Wave A3 opening-hook motions
    "reconcile_officers": "chancellor", "hush_bastard": "chancellor",
    "legitimise_bastard": "chaplain", "deny_bastard": "chancellor",
    "hush_affair": "chancellor", "buy_cargo": "steward",
    # CASES C5a: the spymaster looks into a case; closing one is the chancellor's
    "inquire": "spymaster", "close_inquiry": "chancellor",
    # crime-flow E1: the case page's orders on a soul, as the orders use them - a search is
    # the marshal's (else the spymaster carries it), a watch and letters read the spymaster's
    "search_suspect": "marshal", "watch_suspect": "spymaster", "read_letters_suspect": "spymaster",
    "war_counsel": "marshal", "town_relief": "steward", "order_inspection": "chancellor",
    "ask_aid": "steward", "levy_subsidy": "steward",
}
# kept for any reader of the old name: the marshal's kinds
MARSHAL_KINDS = tuple(k for k, v in MOTION_SEAT.items() if v == "marshal")
OVERRULE_COST = -5            # opinion toward the lord, per word over the table
MARSHAL_TWICE_DAYS = 90
MARSHAL_TWICE_COST = -10      # on top, when the marshal is overruled again
MARSHAL_TWICE_FACT = "the marshal has twice been overruled at the board"


def _officer_cid(conn, fe, state, title_id, office, seated, pid=None):
    """The officer of a seat: the finance snapshot's man (steward / marshal),
    else whoever of the seated table holds the role, else - the chancellor,
    spymaster and chaplain have no finance snapshot - the holder of that seat on
    the lord's council (officer_missions.seat_holder). None when it sits empty."""
    cid = ((state.get(office) or {}).get(title_id) or {}).get("cid")
    if cid:
        return cid
    if seated:
        for c_id, roles in fe._rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.roles "
                      "ORDER BY c.id", {"ids": list(seated)}):
            if any(str(r).strip().lower() == office for r in (roles or [])):
                return c_id
    if pid:
        try:
            from db import officer_missions
            held = officer_missions.seat_holder(conn, pid, office)
            if held:
                return held
        except Exception as exc:
            print(f"[council] the {office}'s seat was not read: {exc}")
    return None


def supporter_cast_with_reason(conn, pid, title_id, spec, voter, seated=()):
    """Same stake/coercion reader as `supporter_cast`, returning
    `(cast, reason)` so callers can pass `forced_cast` and `forced_reason` into
    `poll_one()` BEFORE generating the voter's aloud 'why' and private 'note'
    (eliminating post-hoc vote-vs-speech inversions)."""
    try:
        if not spec or not spec.get("kind"):
            return None, ""
        from db import blackmail
        bound = blackmail.bound_vote_of(conn, voter, title_id, spec, consume=False)
        if bound in ("for", "against"):
            return bound, "a private threat over your secret compels your hand"
        from db import matters
        side = matters.council_stake_side(conn, pid, title_id, spec, voter, seated)
        if side not in ("for", "against"):
            return None, ""
        reason = ""
        try:
            raw = matters.stakes_raw(conn, pid, spec["kind"], spec.get("args"),
                                     title_id=title_id,
                                     fiscal_key=spec.get("fiscal_key") or "",
                                     seated=seated) or []
            for s in raw:
                if s.get("cid") == voter and s.get("side") == side:
                    reason = str(s.get("why") or s.get("reason") or "").strip()
                    if reason:
                        break
        except Exception:
            reason = ""
        return side, reason or "your own standing and interest in this matter are directly tied to this outcome"
    except Exception as exc:
        print(f"[council] supporter reason check skipped: {exc}")
        return None, ""


def supporter_cast(conn, pid, title_id, spec, voter, seated=()):
    """THE STAKE A COUNCILLOR HOLDS (SUPPORTS 1.8, widened by the matters epic):
    'for' / 'against' when `voter` has a stake in the motion, else None (his own
    vote stands). It is matters.council_stake_side - the SAME reader the docket's
    "who stands where" uses (matters._stakes_for): the wronged and their kin want
    a deed pressed, its beneficiaries do not; the beneficiaries of an officer's
    crimes will not put out the man who feeds them; an officer's own ask has
    him for it. A stake votes his side unless the councillor holds the LORD at
    supports.LORD_LOYAL_SCORE (60) or over, when he votes as he would have
    anyway. Mechanical, no prompt."""
    try:
        if not spec or not spec.get("kind"):
            return None
        # BLACKMAILED (C7): a vote bound on THIS motion bends his division before any
        # stake or loyalty - coercion over a shameful secret binds even a loyal
        # councillor. Only the vote bends: his speech stays his own. Beside (after)
        # it matters.council_stake_side still reads C2's plot vote side.
        from db import blackmail
        bound = blackmail.bound_vote_of(conn, voter, title_id, spec, consume=False)
        if bound in ("for", "against"):
            return bound
        from db import matters
        return matters.council_stake_side(conn, pid, title_id, spec, voter, seated)
    except Exception as exc:
        print(f"[council] supporter check skipped: {exc}")
        return None


def settle_fiscal(conn, pid, title_id, spec, carry_out, by, against=False,
                  seated=()):
    """Settle a structured motion. `carry_out` runs it through apply_decision;
    `against` marks a decree over the table's count (it costs the officer's
    regard). Marks the fiscal matter heard when it is carried or decreed.
    Returns the tail the chair's line takes ('' when nothing was attempted)."""
    return settle_fiscal_ex(conn, pid, title_id, spec, carry_out, by,
                            against=against, seated=seated)["tail"]


def settle_fiscal_ex(conn, pid, title_id, spec, carry_out, by, against=False,
                     seated=()):
    """settle_fiscal's single door, with the outcome told: {"tail", "ok",
    "attempted", "reason"}.

    THE AGENDA IS POPPED HERE, ON SETTLE (matters epic A1.3): a motion put to
    the table stays on the lord's agenda until a decision SETTLES it - carried
    and done, rejected, or killed by his word. A carried motion that could not be
    done (the chest cannot pay) is NOT settled: it stays on the agenda, off the
    floor, for the next sitting. Every door that settles a structured motion (the
    division, the one-shot division, the lord's decree, the absent council)
    comes through here."""
    from db import finance_engine as fe
    from db import finance_matters as fmat
    from db import finance_sweep as fsw
    tail = ""
    ok, reason = False, ""
    # THE OFFICER OF THE SEAT IS FOUND BEFORE THE MOTION RUNS: a carried
    # dismiss_officer would otherwise remove the very man whose regard the
    # overrule costs, and the cost would silently skip.
    overruled_cid = None
    if against:
        office0 = MOTION_SEAT.get(spec.get("kind"), "steward")
        overruled_cid = _officer_cid(conn, fe, fe._load_state(conn), title_id,
                                     office0, seated, pid=pid)
    if carry_out:
        from db import matters as _mt_sm
        if spec.get("kind") in ("war_counsel", "town_relief", "order_inspection") or spec.get("kind") in getattr(_mt_sm, "FEUDAL_MOTION_KINDS", ()):
            res = _mt_sm.apply_strategic_motion(conn, pid, title_id, spec["kind"], dict(spec.get("args") or {}), by=by)
        else:
            res = fsw.apply_decision(conn, fe, pid, title_id,
                                     {"kind": spec.get("kind"),
                                      "args": dict(spec.get("args") or {})}, by=by)
        ok = bool(res.get("ok"))
        if ok:
            tail = "— and it is done"
            # the sitting's record names what was done and when (a carried
            # press_case: the court, its day, the summoned - bug inbox 10-30),
            # ON the motion's own entry (settle_motion writes it), and only
            # when this spec is the motion on the floor: an entry of its own
            # survived an overrule, and a docket seal of another matter
            # dropped it into whatever sitting was running.
            if res.get("effect_line"):
                try:
                    import parley_session as _ps_fx
                    _ps_fx.note_motion_effect(spec, res["effect_line"])
                except Exception as exc:
                    print(f"[council] the press's sitting was not minuted: {exc}")
        else:
            reason = str(res.get("reason") or res.get("error") or "failed")
            tail = f"— but it could not be done: {reason}"
    if spec.get("kind") == "post_handoff" and not carry_out:
        # the table (or the lord's word) refused it: nothing was moved when it
        # was staged, so closing the record is all there is to do
        try:
            from db import household_roles
            row_h = fe._one(conn, "MATCH (g:GameState) RETURN g.current_date")
            household_roles.close_handoff(
                conn, (spec.get("args") or {}).get("handoff_id") or "", "declined",
                row_h[0].toordinal() if row_h and row_h[0] else 0)
        except Exception as exc:
            print(f"[council] handoff not closed: {exc}")
    if spec.get("kind") == "start_work" and not carry_out:
        # FR13 E6: the steward's Day-1 works proposal voted down or overruled leaves Before You
        # (stood down for good; its Week-1 bound no longer has to run out first)
        try:
            from db import opening_works as _ow_sd
            _a = dict(spec.get("args") or {})
            _rec = _ow_sd.record(conn, pid)
            if _rec and _rec.get("key") and _rec.get("key") == _a.get("key")                     and str(_rec.get("county_id") or _a.get("county_id") or "") == str(_a.get("county_id") or ""):
                _ow_sd._stand_down(conn, _a.get("county_id") or _rec.get("county_id") or "", _rec)
        except Exception as exc:
            print(f"[council] opening works stand-down skipped: {exc}")
    # apply_decision loads and saves the state itself: read it after.
    state = fe._load_state(conn)
    if against:
        office = MOTION_SEAT.get(spec.get("kind"), "steward")
        cid = overruled_cid
        if cid:
            fe._bump_opinion(conn, cid, pid, OVERRULE_COST)
            if office == "marshal":
                row = fe._one(conn, "MATCH (g:GameState) RETURN g.current_date")
                today = row[0].toordinal() if row and row[0] else 0
                seen = state.setdefault("overruled", {}).setdefault(
                    title_id, {}).setdefault("marshal", [])
                seen.append(today)
                seen[:] = [d for d in seen if today - d <= MARSHAL_TWICE_DAYS]
                if len(seen) >= 2:
                    fe._bump_opinion(conn, cid, pid, MARSHAL_TWICE_COST)
                    facts = state.setdefault("facts", {}).setdefault(title_id, [])
                    if MARSHAL_TWICE_FACT not in facts:
                        facts.append(MARSHAL_TWICE_FACT)
    # Heard when the table carried it or the lord ruled; a motion the table
    # lost and he let stand is not heard, and the pressure brings it back. A
    # motion carried that COULD NOT BE DONE (the chest short) is not heard
    # either: mark_heard now pops an officer's ask, and an order that failed
    # must leave it standing (as the agenda below does).
    # A pressed skim charge (an agenda item keyed fiscal:<t>:skim_found) while the
    # steward still sits leaves the finding unheard, so the dismissal stands
    # (matters._skim_pressed_steward_seated, the docket path's same guard).
    # A press the lord OVERRULED or killed by decree (no carry_out: no charge pressed)
    # leaves it unheard too while the steward still holds office: declining a public
    # trial must not take away "Dismiss the steward" (review Carbon rev2).
    _skim_held = False
    if spec.get("fiscal_key") == "skim_found" and spec.get("kind") == "press_case":
        try:
            from db import matters as _mt_sk
            if not carry_out:
                _sk_sid = (((state.get("audit_last") or {}).get(title_id) or {}).get("steward_id") or "")
                _sk_roles = _mt_sk._rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles",
                                         {"c": _sk_sid}) if _sk_sid else []
                _skim_held = bool(_sk_roles) and "Steward" in (_sk_roles[0][0] or [])
            else:
                _skim_held = _mt_sk._skim_pressed_steward_seated(conn, state, {
                    "title_id": title_id,
                    "ref": {"fiscal_key": "skim_found",
                            "deed_id": (spec.get("args") or {}).get("deed_id") or ""}})
        except Exception as exc:
            print(f"[council] skim press check skipped: {exc}")
    if spec.get("fiscal_key") and not _skim_held \
            and (ok if carry_out else by == "decree"):
        fmat.mark_heard(state, title_id, spec["fiscal_key"])
    fe._save_state(conn, state)
    # AFTER the state save above: matters loads and saves the same blob.
    try:
        from db import matters
        if (not carry_out) or ok:
            matters.settle_on_agenda(conn, spec)
            try:
                # the division is counted and settled: the one-motion vote binds are spent (C7)
                from db import blackmail
                blackmail.consume_votes_for_motion(conn, title_id, spec, seated)
            except Exception as exc:
                print(f"[council] blackmail votes not consumed: {exc}")
        else:
            matters.mark_on_floor(conn, spec, False)   # undecided: back off the floor
    except Exception as exc:
        print(f"[council] agenda settle skipped: {exc}")
    return {"tail": tail, "ok": ok, "attempted": bool(carry_out), "reason": reason}
