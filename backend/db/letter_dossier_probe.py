"""
Letter dossier probe - a letter's writer knows its reader as the parley prompt does.

THE BUG (11-04, report 001652 + user): a sister's NEWS letter opened "To my Lord Count..."
while her reply in the same thread was warm: the news drafter (db/word.py _letter_payload)
was given the sender's opinion/trust words and nothing of the kinship, the bond, the past.
User: "make sure they get the same info they do in the dialogue prompt, so they really have
the full picture". Now every letter lane carries main.letter_dossier (the parley's own
get_known_facts_about_others, reader as the one soul present, the room framing turned to a
letter's): word._letter_payload['what_you_know'] and post_engine._reply_snapshot['dossier'].

Pins:
  1. letter_dossier(kin -> lord) names the lord in its own section, says the writer is
     far from him, carries the kin relation and the exact feelings, and has no clothing line.
  2. The writer's own profile rides with it (SECTION 1.1).
  3. post_engine.writer_dossier reaches it through the live main; word._letter_payload puts
     it under 'what_you_know'; the reply snapshot carries it as 'dossier'.
  4. A placeholder / unknown cid gives "" (the letter is written as before), never a throw.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe letter_dossier_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import post_engine as pe  # noqa: E402
from db import word  # noqa: E402

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(q, p=None):
    r = main.conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


pid = (rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id LIMIT 1") or [[None]])[0][0]
check("a lord in the world", bool(pid))

# a living, non-placeholder kinsman of the lord (any world has his kin)
kin = rows(
    "MATCH (p:Character {id: $p})-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(k:Character) "
    "WHERE coalesce(k.is_dead, false) = false AND coalesce(k.is_placeholder, false) = false "
    "RETURN k.id, k.name LIMIT 1", {"p": pid}) if pid else []
check("a living kinsman of the lord", bool(kin), "none found")

if pid and kin:
    kid, kname = kin[0]
    d = main.letter_dossier(main.conn, kid, pid)
    print(f"  (dossier for {kname} -> lord: {len(d)} chars)")
    check("1. the reader has his own section", "THE ONE YOU ARE WRITING TO" in d, d[:300])
    check("1. the writer is told he is far away",
          "far from you; you are writing them a letter" in d and "Physically Present" not in d)
    check("1. the kin relation is told",
          any(w in d for w in ("Sibling", "Parent", "Child", "Spouse", "Brother", "Sister",
                               "Father", "Mother", "Son", "Daughter", "Husband", "Wife",
                               "marriage")), d[:600])
    check("1. the exact feelings are told inline", "Your Feelings Toward Them (exact" in d)
    check("1. no clothing line (not seen from afar)", "Clothing:" not in d)
    check("2. the writer's own profile rides with it", "SECTION 1.1" in d)

    def _same(x):
        # the same dossier (built afresh each call: compare its shape, not its bytes)
        return bool(x) and "THE ONE YOU ARE WRITING TO" in x and "SECTION 1.1" in x             and abs(len(x) - len(d)) < 400
    check("3. post_engine.writer_dossier reaches it",
          _same(pe.writer_dossier(main.conn, kid, pid)))
    payload = word._letter_payload(main.conn, kid, pid, ["A fact."], None)
    check("3. the news drafter's payload carries it as what_you_know",
          _same(payload.get("what_you_know")), str(list(payload)))
    fake = {"id": "ltr_probe_dossier", "recipient_cid": kid, "sender_cid": pid,
            "body": "Sister, write to me.", "intent": "affection"}
    try:
        snap = pe._reply_snapshot(main.conn, fake)
        check("3. the reply snapshot carries it as dossier", _same(snap.get("dossier")))
    except Exception as exc:
        check("3. the reply snapshot carries it as dossier", False, repr(exc))

check("4. an unknown writer gives empty, no throw",
      main.letter_dossier(main.conn, "no_such_soul", pid or "x") == "")
check("4. writer == reader gives empty", main.letter_dossier(main.conn, pid or "x", pid or "x") == "")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
