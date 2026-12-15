"""The division's mechanics, without a model: counting, parsing, settling.

No world and no LLM — this is arithmetic and string matching, which is exactly
the half of a division that must never be left to a model. The model supplies
judgement (which way each soul goes); the count, the tie, the settling and the
ceremony are all mechanical, the same law the challenge dice keep.

    backend\\.venv\\Scripts\\python.exe backend\\db\\division_probe.py

Two bugs came out of writing it, both live:
  * `split()[0]` is not a first name — "Sir Godwin of Larkhold" registered
    "Sir", so the model's own "Godwin" matched nothing and his vote was lost.
  * a soul the model never named is UNRECORDED, not abstaining; the chair
    needs that difference to know whether to ask again.
"""
import os
import sys

BACK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, BACK)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import council_division as cd  # noqa: E402
import parley_session as ps  # noqa: E402

PASS, FAIL = [], []


def check(label, ok):
    (PASS if ok else FAIL).append(label)
    print(("PASS " if ok else "FAIL ") + label)


# --- the count ------------------------------------------------------------
seated = ["a", "b", "c", "d", "e"]
votes = {"a": "for", "b": "for", "c": "against", "d": "abstain"}
r = cd.count(votes, seated)
check("a majority carries (2-1)", r["standing"] == "carried")
check("abstentions are counted but do not decide", r["tally"]["abstain"] == 1)
check("a soul who never answered is UNRECORDED, not an abstention",
      r["unrecorded"] == 1 and r["tally"]["abstain"] == 1)

r2 = cd.count({"a": "for", "b": "against"}, ["a", "b"])
check("an even table is TIED, never 'undecided'", r2["standing"] == "tied" and r2["tied"])

# THE CHAIR VOTES LIKE EVERY COUNCILLOR (user 12-02): his 'for' is counted,
# so 2-2 among the others with the chair for is carried 3-2, not a tie.
r3 = cd.count({"a": "for", "b": "for", "c": "for", "d": "against", "e": "against"},
              ["a", "b", "c", "d", "e"], chair_id="a")
check("the chair votes with the rest (3-2 carried)",
      r3["standing"] == "carried" and r3["tally"]["for"] == 3
      and r3["unrecorded"] == 0)

# --- parsing --------------------------------------------------------------
voters = [{"id": "c1", "name": "Aldith Weaver"},
          {"id": "c2", "name": "Sir Godwin of Larkhold"}]
got = cd._parse(
    '{"Aldith Weaver": {"cast":"for","why":"the mill needs it"},'
    ' "Godwin": {"cast":"against","why":"we have no men"}}', voters)
check("a full name matches its soul", got.get("c1", {}).get("cast") == "for")
check("a first name matches too", got.get("c2", {}).get("cast") == "against")

bad = cd._parse('{"Aldith Weaver": {"cast":"maybe","why":"hm"}}', voters)
check("an illegal answer is DROPPED, not coerced to a vote", "c1" not in bad)

miss = cd._parse('{"Nobody At All": {"cast":"for","why":""}}', voters)
check("a name nobody owns casts nothing", miss == {})

# --- the register ---------------------------------------------------------
ps.set_formal(True, chair_id="a", ev_id="ev_test", ends_abs=0,
              seated=seated, room_id="loc_test")
ps.put_motion("That the bridge be rebuilt")
ps.settle_motion("That the bridge be rebuilt", "carried")
check("a decided question LEAVES the floor", ps.formal_motion() == "")
check("...and is written to the record",
      any("carried" in d for d in ps.formal_decided()))

ps.put_motion("That the tithe be raised")
ps.settle_motion("That the tithe be raised", "tied")
check("a TIE does not settle — the question still stands",
      ps.formal_motion() == "That the tithe be raised")

ps.settle_motion("That the tithe be raised", "rejected", by_decree=True)
check("a decree names itself in the record",
      any("lord's own word" in d for d in ps.formal_decided()))
ps.set_formal(False)

# --- the ceremony ---------------------------------------------------------
lines = cd.ceremony_lines("Chancellor Otho", "That the bridge be rebuilt",
                          ["Aldith", "Godwin"], [], ["Ealdred"], "CARRIED")
blob = " ".join(t for _, t in lines)
check("the chair calls for hands", "raise your hands" in blob)
check("an empty side is narrated, not skipped", "No hand is raised against" in blob)
check("abstainers keep their hands down", "Ealdred" in blob)

check("two names read as 'X and Y'", cd._names(["A", "B"]) == "A and B")
check("three read as a list with 'and'", cd._names(["A", "B", "C"]) == "A, B and C")

# --- the phases: a vote may happen in exactly ONE of them -----------------
ps.set_formal(True, chair_id="a", ev_id="ev_p", ends_abs=0, seated=seated,
              room_id="loc_p")
check("a sitting opens on the MATTER, with no question moved",
      ps.formal_phase() == ps.PHASE_MATTER and ps.formal_motion() == "")
check("...and no vote may be recorded there", not ps.voting_open())

ps.put_motion("That the bridge be rebuilt")
check("moving a question opens the DEBATE", ps.formal_phase() == ps.PHASE_DEBATE)
check("THE BUG THAT STARTED THIS: a standing motion does NOT open the voting",
      not ps.voting_open())

ps.set_phase(ps.PHASE_DIVIDING)
check("only the division itself opens the voting", ps.voting_open())

ps.settle_motion("That the bridge be rebuilt", "carried")
check("a counted question closes the voting again", not ps.voting_open())
check("...and leaves the sitting COUNTED, not back at the matter",
      ps.formal_phase() == ps.PHASE_COUNTED)

# --- the chair's timing ---------------------------------------------------
check("no motion is moved before the matter has been chewed on",
      not cd.chair_should_move_motion(1, 2, False))
check("a matter talked out lets the chair move one",
      cd.chair_should_move_motion(4, 2, False))
check("...and a table still pressing to speak does not",
      not cd.chair_should_move_motion(4, 9, False))
check("a table that will not stop is brought to a motion anyway",
      cd.chair_should_move_motion(cd.MAX_TURNS_ON_MATTER, 10, False))

check("NO SNAP DIVISIONS: a fresh motion cannot be put to the hands",
      not cd.chair_should_divide(1, 1, True))
check("an argued-out motion can", cd.chair_should_divide(4, 3, False))
check("a hard cap divides even a table still arguing",
      cd.chair_should_divide(cd.MAX_TURNS_ON_MOTION, 10, False))
check("everyone having spoken is enough on its own",
      cd.chair_should_divide(cd.MIN_TURNS_ON_MOTION, 9, True))

check("the loudest appetite is read off the bids",
      cd.top_bid_of({"a": {"bid": 3}, "b": {"bid": 7}}) == 7)
check("a silent round reads 0", cd.top_bid_of({}) == 0)
check("a malformed bid card cannot crash the chair's judgement",
      cd.top_bid_of({"a": {"bid": None}, "b": {}}) == 0)

# The turn counter drives all of it.
ps.set_phase(ps.PHASE_MATTER)
ps.note_turn(); ps.note_turn()
check("turns are counted within a phase", ps.turns_in_phase() == 2)
ps.put_motion("That the tithe be raised")
check("...and reset when the sitting moves on", ps.turns_in_phase() == 0)

# --- the poll's prompt shape ---------------------------------------------
h1 = cd.poll_head("That the bridge be rebuilt", "Otho", "Otho",
                  [("Otho", "It is falling down.")])
h2 = cd.poll_head("That the bridge be rebuilt", "Otho", "Otho",
                  [("Otho", "It is falling down.")])
check("THE HEAD IS BYTE-IDENTICAL across a poll (the whole cache trick)",
      h1 == h2)
b1 = cd.voter_block({"id": "c1", "name": "Aldith", "visible_traits": ["Bold"],
                     "goals": ["keep the mill"]}, "Toward your lord — warm")
check("the soul rides the TAIL, never the head",
      "Aldith" in b1 and "Aldith" not in h1)
check("the tail carries what the head cannot afford ten of",
      "keep the mill" in b1 and "Toward your lord" in b1)
ps.set_formal(False)

print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
for f in FAIL:
    print("  FAILED: " + f)
sys.exit(1 if FAIL else 0)
