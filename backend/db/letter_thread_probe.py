"""
Letters are a very slow conversation (user, 2026-11-03) - headless probe.

  1. GISTS       - a gist given at the mint is stored; with none, the first
                   sentence (cut at a sentence end, 200 chars) stands in.
  2. THREAD      - letter_thread_block lists only DELIVERED letters, oldest
                   first, the last 3 in full and older ones by gist; a body
                   over 1,200 chars is quoted by its gist; the lord's
                   unopened letters, drafts and letters on the road are left
                   out; the header is the orchestrator's verbatim line.
  3. MEMORY      - a received letter with a gist leaves a long memory about
                   the sender, once; a reply's answered_gist lands on the
                   letter answered.
  4. PARLEY      - the thread rides the parley's PER-TURN block and never the
                   byte-stable knowledge section (source assertions).
  5. NO CANNED   - the old fixed letter bodies are gone from the source; the
                   sealed instruments mint under NO_LLM as schedule only
                   (narration); a soul-voiced letter carries the NO_LLM
                   marker only under that flag, and with a live model it is
                   HELD (never a fixed body).

Runs on a COPY of the world (probe_letters' scaffolding).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import probe_letters as PL  # noqa: E402
from probe_letters import (check, fresh_world, open_world, close_world, wire,  # noqa: E402
                           world_ids, set_clock, member)

HEADER_START = "LETTERS BETWEEN YOU AND "
HEADER_END = ("(oldest first; the older ones in brief). They are part of what "
              "has passed between you: remember them as you would a "
              "conversation.")

BACKEND = os.path.join(os.path.dirname(__file__), "..")


def _src(*parts):
    with open(os.path.join(BACKEND, *parts), encoding="utf-8") as fh:
        return fh.read()


def _deliver(pe, conn, lid, state, minute, to_hand_of=None):
    lt = pe.load_letter(conn, lid)
    lt["sent_minute"] = minute
    pe.save_letter(conn, lt)
    if to_hand_of:
        pe._give_item(conn, lid, to_hand_of)
    pe.set_state(conn, lt, state)
    return pe.load_letter(conn, lid)


def scenario_threads():
    db, conn = open_world(fresh_world("thread"))
    wire(conn)
    from db import post_engine as pe, drama_engine as de, letter_form as lf
    from db.household_generator import ensure_castle_household
    pid, fort = world_ids(conn)
    ensure_castle_household(conn, fort)
    set_clock(conn)
    roster = de._load_roster(conn, fort)
    npc = member(roster, "steward")
    if not npc:
        check("thread: the world has a soul to write to", False)
        close_world(db, conn)
        return
    nid = npc["cid"]
    now = pe._now_abs(conn)

    # ---- 1. gists
    g = lf.first_sentence_gist("The roof is mended. The rest can wait until spring.")
    check("gist: first sentence at a sentence end", g == "The roof is mended.")
    long_one = lf.first_sentence_gist("word " * 120)
    check("gist: a sentence-less body is cut at 200 chars",
          0 < len(long_one) <= 203)
    a = pe.create_letter(conn, pid, nid, "I ask for the rents. Send them soon.",
                         origin="player", gist="The lord asks his steward for the rents.")
    la = pe.load_letter(conn, a)
    check("gist: a gist given at the mint is stored on the blob",
          la.get("gist") == "The lord asks his steward for the rents.")
    check("gist: letter_gist falls back to the first sentence",
          pe.letter_gist({"body": "Rents are low. Very low."}) == "Rents are low.")

    # ---- 2. the thread
    check("thread: empty string when nothing was delivered",
          pe.letter_thread_block(conn, pid, nid, nid) == "")
    t0 = now - 8 * 1440
    # L1 lord -> npc, delivered to the NPC's hand (old, by gist)
    la = _deliver(pe, conn, a, "delivered_hand", t0, to_hand_of=nid)
    # L2 npc -> lord, read
    b = pe.create_letter(conn, nid, pid, "The rents come to forty shillings. The harvest was thin.",
                         origin="reply", gist="The steward reports the rents at forty shillings.")
    _deliver(pe, conn, b, "read", t0 + 100)
    # L3 lord -> npc, read (the NPC replied)
    c = pe.create_letter(conn, pid, nid, "Send twenty to the mason.", origin="player")
    _deliver(pe, conn, c, "replied", t0 + 200, to_hand_of=nid)
    # L4 npc -> lord, read, with a huge body (> 1,200 chars): quoted by gist
    big = ("The mill wants a new wheel. " + "It is a long tale. " * 90)
    d = pe.create_letter(conn, nid, pid, big, origin="reply",
                         gist="The steward says the mill needs a new wheel.")
    lt_d = pe.load_letter(conn, d)
    lt_d["body"] = big  # past NPC_BODY_MAX the mint trims it; keep it long
    pe.save_letter(conn, lt_d)
    _deliver(pe, conn, d, "read", t0 + 300)
    # L5, L6 npc -> lord: delivered but NOT opened; L7 lord -> npc on the road;
    # L8 a draft
    e = pe.create_letter(conn, nid, pid, "UNOPENED-ONE.", origin="reply")
    _deliver(pe, conn, e, "delivered_hand", t0 + 400)
    f = pe.create_letter(conn, pid, nid, "ON-THE-ROAD.", origin="player")
    _deliver(pe, conn, f, "in_transit", t0 + 500)
    h = pe.create_letter(conn, nid, pid, "", origin="instrument",
                         draft={"purpose": "kin_home", "facts": ["x"], "deliver": "hand"})
    # one more opened letter makes four delivered after the oldest
    i = pe.create_letter(conn, nid, pid, "Thanks for the twenty. The mason is paid.", origin="reply")
    _deliver(pe, conn, i, "read", t0 + 600)

    blk = pe.letter_thread_block(conn, pid, nid, nid)
    lines = blk.split("\n")
    check("thread: header is the verbatim line",
          lines[0].startswith(HEADER_START) and lines[0].endswith(HEADER_END))
    body_lines = lines[1:]
    check("thread: only delivered letters (5 listed: 1, 2, 3, 4 and the last)",
          len(body_lines) == 5)
    check("thread: unopened, in-transit and draft letters are left out",
          "UNOPENED-ONE" not in blk and "ON-THE-ROAD" not in blk
          and "kin_home" not in blk)
    check("thread: oldest first", "rents" in body_lines[0].lower()
          and "mason is paid" in body_lines[-1])
    check("thread: the older two are by gist, not quoted",
          '"' not in body_lines[0] and '"' not in body_lines[1]
          and "The lord asks his steward for the rents." in body_lines[0]
          and "forty shillings" in body_lines[1])
    check("thread: the last 3 are quoted in full except an over-long body",
          '"Send twenty to the mason."' in body_lines[2]
          and "The steward says the mill needs a new wheel." in body_lines[3]
          and '"' not in body_lines[3]
          and '"Thanks for the twenty. The mason is paid."' in body_lines[4])
    check("thread: who is 'you' and who is named",
          body_lines[1].split(" wrote:")[0].endswith("you")
          and not body_lines[0].split(" wrote:")[0].endswith("you"))
    check("thread: dated in the game's own words",
          any(m in body_lines[2] for m in
              ("January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December")))
    check("thread: the lord's side of the same thread is the mirror",
          pe.letter_thread_block(conn, pid, nid, pid).count("\n") == 5)
    check("thread: exclude drops the letter being answered",
          "mason is paid" not in pe.letter_thread_block(conn, pid, nid, nid, exclude=(i,)))
    # the unopened one, once the lord opens it, joins
    pe.set_state(conn, pe.load_letter(conn, e), "read")
    check("thread: a letter the lord opens joins the thread",
          "UNOPENED-ONE" in pe.letter_thread_block(conn, pid, nid, nid))

    # ---- 3. memory
    mems = pe._rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                          "WHERE m.id STARTS WITH 'mem_ltr_' RETURN m.id, m.subjective_summary",
                    {"c": nid})
    check("memory: no letter memory yet (no gist on the lord's letters)",
          not any("rents" in (r[1] or "") and "lord asks" in (r[1] or "") for r in mems))
    lt_a = pe.load_letter(conn, c)
    pe.create_reply(conn, lt_a, "As you ask.", gist="The steward will send twenty.",
                    answered_gist="The lord tells his steward to send twenty to the mason.")
    lt_a2 = pe.load_letter(conn, c)
    mems = pe._rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode)"
                          "-[:ABOUT_CHARACTER]->(t:Character {id: $t}) "
                          "WHERE m.id STARTS WITH 'mem_ltr_' RETURN m.id, m.subjective_summary",
                    {"c": nid, "t": pid})
    check("memory: the reply's answered_gist is kept on the letter answered",
          lt_a2.get("gist") == "The lord tells his steward to send twenty to the mason.")
    check("memory: the replier keeps a long memory of it, about the lord",
          len(mems) == 1 and "mason" in mems[0][1])
    pe.write_letter_memory(conn, nid, lt_a2, now, lt_a2["gist"])
    mems2 = pe._rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                           "WHERE m.id STARTS WITH 'mem_ltr_' RETURN m.id", {"c": nid})
    check("memory: never written twice for one letter", len(mems2) == 1)
    # an NPC receiving a letter that HAS a gist
    k = pe.create_letter(conn, pid, nid, "Meet me at the gate.", origin="player",
                         gist="The lord asks the steward to meet him at the gate.")
    lk = pe.load_letter(conn, k)
    pe._give_item(conn, k, nid)
    pe._receive_memory(conn, lk, now)
    mems3 = pe._rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                           "WHERE m.id = $m RETURN m.id", {"c": nid, "m": f"mem_ltr_{k}_{nid}"})
    check("memory: receiving a letter with a gist writes its long memory", len(mems3) == 1)
    close_world(db, conn)


def scenario_parley_source():
    main_src = _src("main.py")
    ks = main_src.index("    _knowledge = (")
    ke = main_src.index("system_prompt = (DLG_STATIC_CRITICAL", ks)
    knowledge = main_src[ks:ke]
    check("parley: the knowledge section does not carry the letters",
          "letter_thread_block" not in knowledge and "letters_block" not in knowledge)
    check("parley: the thread rides the per-turn user prompt",
          "+ letters_block" in main_src
          and main_src.index("+ letters_block") > main_src.index("user_prompt = ("))
    check("parley: the thread is built from post_engine.letter_thread_block",
          "_pe_lt.letter_thread_block(" in main_src)


def scenario_no_canned():
    # source assertions: the old fixed voices are gone
    gone = [
        ("db/drama_engine.py", ["All are well at home", "Burn this when you have read it",
                                "passed me at the stair", "harvest came in thin but nobody"]),
        ("db/post_engine.py", ["Your letter warmed the hour", "burned nothing",
                               "I am my own master", "weigh it and send",
                               "worth the ink"]),
        ("db/finance_engine.py", ["By the king's writ", "church roof wants lead",
                                  "Set down by your servant"]),
        ("db/finance_sweep.py", ["To our faithful lord", "To our lord"]),
        ("db/finance_loans.py", ["I would not have it come between us",
                                 "Pray settle it"]),
        ("db/war_engine.py", ["To our sworn vassal"]),
    ]
    for path, needles in gone:
        src = _src(*path.split("/"))
        check(f"canned: {path} no longer carries its fixed voice",
              not any(n in src for n in needles))

    db, conn = open_world(fresh_world("canned"))
    wire(conn)
    from db import post_engine as pe, instrument_cover as ic, drama_engine as de
    from db.household_generator import ensure_castle_household
    pid, fort = world_ids(conn)
    ensure_castle_household(conn, fort)
    set_clock(conn)
    roster = de._load_roster(conn, fort)
    npc = member(roster, "steward")
    sched = "Under the king's seal: a geld of 5s is assessed upon the lord's lands."
    lid = ic.mint_sealed(conn, "geld_writ", npc["cid"], pid, sched, intent="summons")
    lt = pe.load_letter(conn, lid) if lid else None
    check("canned: a sealed instrument mints under NO_LLM as the schedule alone",
          lt is not None and lt["body"] == sched and lt.get("narration") is True
          and lt["origin"] == "instrument" and "Beneath the seal" not in lt["body"])

    # soul-voiced letter under NO_LLM: the plain marker, delivered at once
    lid2 = pe.create_letter(conn, npc["cid"], pid, "", origin="drama",
                            draft={"purpose": "kin_home", "facts": ["x"], "deliver": "hand"})
    l2 = pe.load_letter(conn, lid2)
    check("canned: under NO_LLM a soul-voiced letter carries the plain marker",
          l2["body"] == pe.NO_LLM_MARKER and not l2.get("draft"))

    # the reply understudy under NO_LLM answers with the marker; live, it holds
    k = pe.create_letter(conn, pid, npc["cid"], "A question.", intent="request", origin="player")
    lk = pe.load_letter(conn, k)
    pe._give_item(conn, k, npc["cid"])
    pe.set_state(conn, lk, "delivered_hand")
    now = pe._now_abs(conn)
    os.environ["SOVEREIGN_NO_LLM"] = "0"
    try:
        held = pe._understudy_reply(conn, pe.load_letter(conn, k), now)
        after = pe.load_letter(conn, k)
        live_draft = pe.create_letter(conn, npc["cid"], pid, "", origin="instrument",
                                      draft={"purpose": "love", "facts": ["x"], "deliver": "room"})
        ld = pe.load_letter(conn, live_draft)
    finally:
        os.environ["SOVEREIGN_NO_LLM"] = "1"
    replies = [x for x in pe.all_letters(conn) if x.get("reply_to") == k]
    check("canned: with the model live a failed reply is HELD, never a fixed body",
          held is False and after["state"] == "delivered_hand" and not replies
          and int(after["reply_due_minute"]) >= now + pe.REPLY_RETRY_MIN)
    check("canned: with the model live a soul-voiced letter is minted empty and held",
          ld["body"] == "" and pe.unwritten(conn, ld) and ld["state"] == "queued")
    # the draft lands: finish_draft delivers it where the mint meant
    done = pe.finish_draft(conn, ld, {"body": "Written by the model.", "gist": "A lover writes.",
                                      "greeting": "Dear one,", "closing": "Yours"}, now)
    check("canned: a written draft is delivered and carries its gist",
          done["state"] == "delivered_room" and done["gist"] == "A lover writes."
          and not done.get("draft") and not pe.unwritten(conn, done))
    ok = pe._understudy_reply(conn, pe.load_letter(conn, k), now)
    replies = [x for x in pe.all_letters(conn) if x.get("reply_to") == k]
    check("canned: under NO_LLM the understudy answers with the plain marker",
          ok is True and (not replies or replies[0]["body"] == pe.NO_LLM_MARKER))
    close_world(db, conn)


if __name__ == "__main__":
    for fn in (scenario_threads, scenario_parley_source, scenario_no_canned):
        print(f"--- {fn.__name__} ---")
        try:
            fn()
        except Exception as exc:
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} crashed: {exc}", False)
    P, F = PL.PASSED, PL.FAILED
    print()
    print(f"{len(P)} passed, {len(F)} failed")
    print(f"letter thread probe: {len(P)}/{len(P) + len(F)} checks passed"
          + ("" if not F else "  FAILURES: " + "; ".join(F)))
    try:
        import shutil
        shutil.rmtree(PL.WORK_DIR, ignore_errors=True)
    except Exception:
        pass
    sys.exit(1 if F else 0)
