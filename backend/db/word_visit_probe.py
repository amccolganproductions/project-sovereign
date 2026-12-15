"""
Word at the castle he is VISITING - the 'auto' scope (visits leftovers batch A, 2026-11-05).

THE RULE: news of an event is told to the lord IN PERSON where he stands, and if he rides on
before anyone tells him it is not lost - it becomes the letter it would otherwise have been.

  1. auto at the place he STANDS (a host's keep, away from his seat) -> HERE, flagged
     far_fallback; the host keep's steward tells it in person (span_tell_due) and it is delivered.
  2. HERE-with-fallback news the lord rode away from, unheard when HERE_TTL_MIN runs out, becomes a
     FAR letter (scope far, a sender, by_letter) - not 'lapsed'. Not before the TTL.
  3. An explicit scope HERE (no fallback; a call site's own choice) still lapses at the TTL.
  4. auto at his SEAT while he is abroad stays HOUSEHOLD -> after three days the steward writes
     (the existing household -> letter path).
  5. auto at some third place stays a FAR letter.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe word_visit_probe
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
from db import word, post_engine  # noqa: E402

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


conn = main.conn
pid = word._player(conn)
seat = word.seat_of(conn, pid)
check("a lord and his seat", bool(pid and seat), f"{pid} {seat}")


def _rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# Two other keeps, each with a living adult noble to stand for the news; the first is the host
# whose keep the lord is visiting, the second a third place.
nobles = _rows("MATCH (c:Character) WHERE coalesce(c.is_noble, false) AND "
               "coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
               "RETURN c.id ORDER BY c.id")
places = []
for (cid,) in nobles:
    pl = post_engine.place_of_char(conn, cid)
    if pl and pl != seat and pl not in [p for p, _c in places]:
        places.append((pl, cid))
check("two keeps other than his seat", len(places) >= 2, str(places[:3]))
host, host_noble = places[0]
other, other_noble = places[1]

# Where the lord stands is his LOCATED_IN anchor (the live room map is not wired in a probe).
word._locations = lambda: {}
rows = _rows("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id",
             {"id": pid})
home_anchor = rows[0][0] if rows else seat
host_anchor_row = _rows("MATCH (p:LocationNode {id: $p}) RETURN p.id", {"p": host})
check("the host keep is a node", bool(host_anchor_row), host)


def stand_at(loc):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": pid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"id": pid, "l": loc})


word._lord_travelling = lambda _c, _p: False        # standing, not riding
stand_at(host)
check("he stands at the host's keep", word.lord_place(conn, pid, {}) == host, str(word.lord_place(conn, pid, {})))

# A writer who can sit down (the tie search is not what this probe tests).
real_far_sender = word.far_sender
SENDER = {"cid": None}
word.far_sender = lambda c, p, subjects, place, now_min=None: SENDER["cid"]
SENDER["cid"] = host_noble

now = word._now(conn)


def rec_of(ev):
    return (word._load(conn, ev) or {}).get("word") or {}


# --- 1. at the place he stands: HERE, told in person by the host's steward ---------------------
ev1 = word.send_word(conn, facts=["A brawl broke out in the host's hall."], subjects=[host_noble],
                     origin_id=host, scope="auto", kind="probe_visit_here", at_minute=now - 10)
w1 = rec_of(ev1)
check("1. auto where he stands is HERE (told there and then)", w1.get("scope") == word.HERE, str(w1))
check("1. ... and carries the letter fallback", w1.get("far_fallback") is True, str(w1))
host_stew = word.steward_of(conn, host)
told = word.span_tell_due(conn, now)
t1 = next((t for t in told if t.get("ev_id") == ev1), None)
if host_stew:
    check("1. the host keep's steward tells it in person", t1 is not None and t1.get("teller_cid") == host_stew
          and rec_of(ev1).get("state") == "delivered", str((t1, rec_of(ev1).get("state"))))
else:
    print("  (no steward at the host keep in this world: in-person telling by span_tell_due not asserted)")

# --- 2. unheard by the TTL: the letter it would have been -------------------------------------
stand_at(host)
ev2 = word.send_word(conn, facts=["The host's mill was struck by lightning."], subjects=[host_noble],
                     origin_id=host, scope="auto", kind="probe_visit_gone2", at_minute=now)
check("2. recorded HERE with the fallback", rec_of(ev2).get("scope") == word.HERE
      and rec_of(ev2).get("far_fallback") is True, str(rec_of(ev2)))
stand_at(home_anchor)
word.deliver_pass(conn, events=[], locations={}, clock=False)
check("2. he has ridden on: the word waits, not told, within the TTL",
      rec_of(ev2).get("scope") == word.HERE and rec_of(ev2).get("state") == "pending", str(rec_of(ev2)))
main_now = word._now(conn)
orig_now = word._now
word._now = lambda _c: main_now + word.HERE_TTL_MIN + 30
try:
    word.deliver_pass(conn, events=[], locations={}, clock=False)
finally:
    word._now = orig_now
w2 = rec_of(ev2)
check("2. unheard by the TTL it becomes a FAR letter, not lapsed",
      w2.get("scope") == word.FAR and w2.get("state") == "pending" and w2.get("sender") == host_noble
      and w2.get("by_letter"), str(w2))
check("2. the letter is in the far pass's hands (in the open index)", ev2 in
      [i for i, _d, _w in word._open_items(conn)])

# --- 3. an explicit HERE (no fallback) still lapses --------------------------------------------
stand_at(host)
ev3 = word.send_word(conn, facts=["A muster was called at the host's gate."], subjects=[host_noble],
                     origin_id=host, scope=word.HERE, kind="probe_visit_plain_here", at_minute=main_now)
check("3. explicit HERE carries no fallback", rec_of(ev3).get("far_fallback") is False, str(rec_of(ev3)))
stand_at(home_anchor)
word._now = lambda _c: main_now + word.HERE_TTL_MIN + 60
try:
    word.deliver_pass(conn, events=[], locations={}, clock=False)
finally:
    word._now = orig_now
check("3. ... and lapses at the TTL as before", rec_of(ev3).get("state") == "lapsed", str(rec_of(ev3)))

# --- 4. an event at his seat while abroad stays HOUSEHOLD -> letter after three days -----------
stand_at(host)
ev4 = word.send_word(conn, facts=["A cow calved in the home yard."], subjects=[],
                     origin_id=seat, scope="auto", kind="probe_visit_home", at_minute=main_now + 5)
check("4. auto at his seat while abroad is HOUSEHOLD", rec_of(ev4).get("scope") == word.HOUSEHOLD
      and not rec_of(ev4).get("far_fallback"), str(rec_of(ev4)))
stew = word.steward_of(conn, seat)
word._now = lambda _c: main_now + 5 + word.AWAY_LETTER_MIN + 60
try:
    word.deliver_pass(conn, events=[], locations={}, clock=False)
finally:
    word._now = orig_now
w4 = rec_of(ev4)
check("4. abroad past three days his steward writes (the existing path)",
      (w4.get("scope") == word.FAR and w4.get("sender") == stew and w4.get("by_letter")) if stew
      else w4.get("state") == "lapsed", str(w4))

# --- 5. a third place stays a FAR letter -------------------------------------------------------
SENDER["cid"] = other_noble
ev5 = word.send_word(conn, facts=["A fair was held at the other keep."], subjects=[other_noble],
                     origin_id=other, scope="auto", kind="probe_visit_other", at_minute=main_now + 7)
check("5. auto at a third place is FAR", rec_of(ev5).get("scope") == word.FAR, str(rec_of(ev5)))

word.far_sender = real_far_sender
print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
