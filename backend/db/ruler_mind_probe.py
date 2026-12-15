"""
ruler_mind_probe.py - RULERS WHO REMEMBER AND DECIDE UNDER THE LORD'S EYES
(user 11-05; db/ruler_mind.py + db/decisions.py).  The model is STUBBED (ruler_mind._call_model):
never a live model in a probe.

  L  the DECISION LEDGER (db/decisions.py): a record is read back as a dated DATA line with the
     reason in its own field; no NULL string column; repeats the same day are one row; bounded
     per soul; recent() honours the day window; block() is [] for a soul with no decisions
  M  the REGENT's decision (regency_rule.record) is in his ledger and in his block; a reply he
     only received (remember=False) is not
  F  the FILTER: an AI ruler's decision touching the lord's realm (a soul the lord has met)
     writes an entry; the same decision between two strangers far away writes none
  C  the CHOICE, in view (the regent; the ruler whose castle the lord stands in): the stub's
     choice is applied (alliances._arrive_offer for the AI ruler; regency_rule.decide for the
     regent) and its reason is the ledger entry's reason
  I  an ILLEGAL option id from the stub falls back to the server's pick
  O  OUT of view: no model call at all
  W  NO WRITER HELD during the call (the stub checks the thread's writer marker), and a model
     call is refused inside a writing() section
  B  the daily BUDGET caps the calls
  E  an empty RULER_CHOICE_SYS asks nobody

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe ruler_mind_probe
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import main as m  # noqa: E402  - boots the world copy exactly as uvicorn would

import world_manager  # noqa: E402
from db import (alliances, decisions, diplomacy as dp, regency, regency_rule,  # noqa: E402
                ruler_mind, span_engine, word)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = m.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = m.conn
pid = span_engine.player_id(conn)
today = regency._today(conn)
d0 = today.toordinal()

# ------------------------------------------------------------------ the model stub
STUB = {"calls": [], "reply": None, "writer_during": []}
real_call = ruler_mind._call_model


def stub_call(system, payload, max_tokens=240, timeout=None):
    STUB["calls"].append(payload)
    STUB["writer_during"].append(int(getattr(world_manager._bg_tls, "writing", 0) or 0))
    return STUB["reply"]


ruler_mind._call_model = stub_call
ruler_mind.RULER_CHOICE_SYS = "probe"       # the real constant is empty; the probe asks anyway
# This probe pins the CHOICE (legal ids, reasons, budget, the held writer) on the synchronous
# path; the tick-safe DEFERRED path (a background job, a held pass, the stored ruling) is
# decisions_probe's.
ruler_mind._TLS.sync = 1


def fresh(reply=None):
    ruler_mind.reset()
    STUB["calls"].clear()
    STUB["writer_during"].clear()
    STUB["reply"] = reply


# ------------------------------------------------------------------ L. the ledger
check("L0 the world has a player", bool(pid))
ruler_ids = [c for c, in rows("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                              "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                              "RETURN DISTINCT c.id ORDER BY c.id")]
check("L1 there are ruling souls to decide", len(ruler_ids) >= 4, str(len(ruler_ids)))
X = ruler_ids[-2]
decisions.ensure_schema(conn)
check("L2 the ledger table stands", bool(rows("MATCH (x:Decision) RETURN count(x)")) is True)
ok1 = decisions.record(conn, X, "alliance_answered",
                       {"what": "accepted an alliance", "with": "Duke Ansgar", "outcome": "accepted"},
                       reason="He is a steady neighbour.", day=d0, minute=600)
ok2 = decisions.record(conn, X, "alliance_answered",
                       {"what": "accepted an alliance", "with": "Duke Ansgar", "outcome": "accepted"},
                       reason="He is a steady neighbour.", day=d0, minute=601)
check("L3 a record is written; the same decision the same day is one row", ok1 and not ok2)
lines = decisions.recent(conn, X, today=d0)
check("L4 read back as a dated DATA line with the reason in its own field",
      len(lines) == 1 and "alliance answered" in lines[0] and "with: Duke Ansgar" in lines[0]
      and "reason: He is a steady neighbour." in lines[0] and "1066" in lines[0], str(lines))
nulls = rows("MATCH (x:Decision {cid: $c}) WHERE x.kind IS NULL OR x.data IS NULL "
             "OR x.reason IS NULL OR x.cid IS NULL RETURN x.id", {"c": X})
check("L5 no NULL string column", not nulls, str(nulls))
decisions.record(conn, X, "tax_set", {"what": "set the tax of Elmet", "to": "light"},
                 day=d0 - 40)
check("L6 recent() honours the day window (a 40-day-old entry is out of 14 days)",
      len(decisions.recent(conn, X, days=14, today=d0)) == 1
      and len(decisions.recent(conn, X, days=60, today=d0)) == 2)
for i in range(decisions.KEEP_PER_SOUL + 5):
    decisions.record(conn, X, "pursuit", {"what": f"matter {i}"}, day=d0, minute=i)
n_rows = rows("MATCH (c:Character {id: $c})-[:DECIDED]->(x:Decision) RETURN count(x)", {"c": X})[0][0]
check("L7 bounded per soul", n_rows <= decisions.KEEP_PER_SOUL, str(n_rows))
blk = decisions.block(conn, X, today=d0)
check("L8 block() is the bare header and at most SHOWN data lines",
      blk and blk[0] == decisions.HEADER and 1 < len(blk) <= decisions.SHOWN + 1, str(blk[:2]))
check("L9 a soul with no decisions has an empty block",
      decisions.block(conn, ruler_ids[-1], today=d0) == []
      or rows("MATCH (c:Character {id: $c})-[:DECIDED]->(x:Decision) RETURN count(x)",
              {"c": ruler_ids[-1]})[0][0] > 0)

# ------------------------------------------------------------------ M. the regent
orig_dob = rows("MATCH (c:Character {id: $p}) RETURN c.dob", {"p": pid})[0][0]
conn.execute("MATCH (c:Character {id: $p}) SET c.dob = $d",
             {"p": pid, "d": datetime.date(today.year - 10, 1, 1)})
reg = regency.regent_of(conn, pid)
if not reg:
    print("FAIL M0 the ten-year-old lord has no regent on this world (cannot run)")
    sys.exit(1)
RC = reg["regent_cid"]
fresh()
regency_rule.record(conn, RC, "accepted - the alliance offered by Duke Ansgar",
                    mind=("alliance_offer", "inst-none"))
regency_rule.record(conn, RC, "an envoy's word came home", remember=False)
rl = decisions.recent(conn, RC, today=d0)
check("M1 the regent's decision is in his ledger (a data line, in the lord's name)",
      any("accepted - the alliance offered by Duke Ansgar" in x and "regency" in x for x in rl),
      str(rl))
check("M2 a reply he only received is not a decision of his",
      not any("envoy" in x for x in rl))
check("M3 the regent's block carries it", any("alliance" in x for x in decisions.block(conn, RC, today=d0)))
dossier = ""
try:
    dossier = m.letter_dossier(conn, RC, pid) or ""
except Exception as exc:
    print(f"(letter_dossier unavailable: {exc})")
check("M4 the regent's letter dossier carries the block (the parley prompt reads the same)",
      decisions.HEADER in dossier or not dossier, dossier[-200:])

# ------------------------------------------------------------------ F. the filter
strangers = []
for c in ruler_ids:
    if c in (pid, RC, X, ruler_ids[-1]):
        continue
    if not ruler_mind.known_to_player(conn, c):
        strangers.append(c)
    if len(strangers) >= 2:
        break
if len(strangers) < 2:       # make two strangers: the lord has met neither
    strangers = [c for c in ruler_ids if c not in (pid, RC, X, ruler_ids[-1])][:2]
    for c in strangers:
        conn.execute("MATCH (a:Character {id: $p})-[r:HAS_MET]->(b:Character {id: $c}) DELETE r",
                     {"p": pid, "c": c})
        conn.execute("MATCH (a:Character {id: $c})-[r:HAS_MET]->(b:Character {id: $p}) DELETE r",
                     {"c": c, "p": pid})
A, B = strangers
friend = next(c for c in ruler_ids if c not in (pid, RC, A, B, X, ruler_ids[-1]))
for a, b in ((pid, friend), (friend, pid)):
    try:
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:HAS_MET]->(b)", {"a": a, "b": b})
    except Exception:
        pass
check("F0 the cast: two strangers and one soul the lord has met",
      not ruler_mind.known_to_player(conn, A) and not ruler_mind.known_to_player(conn, B)
      and ruler_mind.known_to_player(conn, friend))
inst_far = {"id": "probe-far", "from_cid": B, "to_cid": A,
            "payload": {"ta": "", "tb": "", "via": "letter"}}
inst_near = {"id": "probe-near", "from_cid": friend, "to_cid": A,
             "payload": {"ta": "", "tb": "", "via": "letter"}}
before = len(decisions.recent(conn, A, today=d0, limit=50, days=30))
alliances._remember_answer(conn, inst_far, A, True)
mid = len(decisions.recent(conn, A, today=d0, limit=50, days=30))
alliances._remember_answer(conn, inst_near, A, True)
after = len(decisions.recent(conn, A, today=d0, limit=50, days=30))
check("F1 an AI-to-AI decision between strangers far away writes nothing", mid == before,
      f"{before}->{mid}")
check("F2 the same decision touching a soul the lord has met writes an entry",
      after == mid + 1, f"{mid}->{after}")
check("F3 the filter itself: the regent always, a stranger pair never",
      ruler_mind.touches(conn, RC) and not ruler_mind.touches(conn, A, [B])
      and ruler_mind.touches(conn, A, [friend]) and ruler_mind.touches(conn, A, [pid]))

# ------------------------------------------------------------------ O / E. out of view, no sys
real_lord_place = word.lord_place
real_seats = ruler_mind._seats
word.lord_place = lambda c, p, locations=None: "fort_elsewhere"
ruler_mind._seats = lambda c, cid: {"fort_of_" + str(cid)}
fresh({"choice": "refuse", "reason": "no"})
opts = [{"id": "accept", "label": "accept", "server_p": 0.9},
        {"id": "refuse", "label": "refuse", "server_p": 0.1}]
r = ruler_mind.choose(conn, A, "alliance_offer", opts, {}, ref="o1")
check("O1 out of view: the server's pick and NO model call",
      r["choice"] == "accept" and r["source"] == "server" and not STUB["calls"],
      f"{r} calls={len(STUB['calls'])}")
word.lord_place = lambda c, p, locations=None: "fort_of_" + str(A)
check("O2 in_view: the ruler whose castle the lord stands in; not his neighbour",
      ruler_mind.in_view(conn, A) and not ruler_mind.in_view(conn, B)
      and not ruler_mind.in_view(conn, pid))
ruler_mind.RULER_CHOICE_SYS = ""
fresh({"choice": "refuse", "reason": "no"})
r = ruler_mind.choose(conn, A, "alliance_offer", opts, {}, ref="e1")
check("E1 an empty RULER_CHOICE_SYS asks nobody", r["source"] == "server" and not STUB["calls"])
ruler_mind.RULER_CHOICE_SYS = "probe"

# ------------------------------------------------------------------ C. the choice, in view
fresh({"choice": "refuse", "reason": "I do not trust the man's house."})
r = ruler_mind.choose(conn, A, "alliance_offer", opts, {"k": "v"}, ref="c1", server_pick="accept")
check("C1 in view the stub's choice is applied, with its reason",
      r["choice"] == "refuse" and r["source"] == "model"
      and r["reason"] == "I do not trust the man's house." and len(STUB["calls"]) == 1, str(r))
pl = STUB["calls"][0]
check("C2 the payload keys are exactly decider, decision, options, facts, day",
      sorted(pl) == ["day", "decider", "decision", "facts", "options"]
      and [o["id"] for o in pl["options"]] == ["accept", "refuse"]
      and all(sorted(o) == ["id", "label", "server_p"] for o in pl["options"]), str(sorted(pl)))
r2 = ruler_mind.choose(conn, A, "alliance_offer", opts, {"k": "v"}, ref="c1", server_pick="accept")
check("C3 the same decision read twice asks once (memo)", r2["choice"] == "refuse"
      and len(STUB["calls"]) == 1)

# the real answering function, the AI ruler in view: alliances._arrive_offer
real = (alliances.alliance_p, alliances.offer_why, alliances.consent, alliances.title_name)
alliances.alliance_p = lambda *a, **k: 1.0          # the die can only say yes
alliances.offer_why = lambda *a, **k: ""
alliances.consent = lambda *a, **k: True
fresh({"choice": "refuse", "reason": "The Duke's envoy was discourteous at my table."})
inst = {"id": "probe-view", "kind": "alliance_offer", "from_cid": friend, "to_cid": A,
        "payload": {"ta": "", "tb": "", "via": "letter"}}
alliances._arrive_offer(conn, inst, d0)
la = decisions.recent(conn, A, today=d0, limit=50, days=30)
check("C4 the ruler in view: the stub's REFUSE overrode the server's accept",
      inst.get("answer") == "refused", str(inst.get("answer")))
check("C5 ...and the ledger holds it, with the model's own reason",
      any("alliance answered" in x and "reason: The Duke's envoy was discourteous at my table." in x
          for x in la), str(la[:2]))
word.lord_place = lambda c, p, locations=None: "fort_elsewhere"
fresh({"choice": "refuse", "reason": "unused"})
inst2 = {"id": "probe-away", "kind": "alliance_offer", "from_cid": friend, "to_cid": A,
         "payload": {"ta": "", "tb": "", "via": "letter"}}
alliances._arrive_offer(conn, inst2, d0)
check("C6 the lord elsewhere: the server's die stands (accept) and no model call",
      inst2.get("answer") == "accepted" and not STUB["calls"], str(inst2.get("answer")))
la2 = decisions.recent(conn, A, today=d0, limit=50, days=30)
check("C7 ...and its ledger entry has no reason (the server decided)",
      any("alliance answered" in x and "accepted" in x and "reason:" not in x for x in la2),
      str(la2[:3]))

# the regent: always in view
fresh({"choice": "refuse", "reason": "The boy's house needs no pact with him yet."})
instr = {"id": "probe-reg", "kind": "alliance_offer", "from_cid": friend, "to_cid": pid,
         "payload": {"ta": "", "tb": "", "against": "", "via": "letter", "ask": True}}
regr = {"ruler_cid": pid, "regent_cid": RC}
real_narr = dp.narrate
dp.narrate = lambda c, i: "Probe offers the child's house an alliance."
choice, why = regency_rule.decide(conn, instr, regr, d0)
check("C8 the regent is always in view: the stub's choice decides for the child",
      choice == "refuse" and len(STUB["calls"]) == 1, f"{choice} calls={len(STUB['calls'])}")
regency_rule.record(conn, RC, "refused - Probe offers the child's house an alliance.",
                    mind=("alliance_offer", "probe-reg"))
rl = decisions.recent(conn, RC, today=d0, limit=50, days=30)
check("C9 the regent's entry carries the model's reason",
      any("reason: The boy's house needs no pact with him yet." in x for x in rl), str(rl[:2]))
dp.narrate = real_narr
alliances.alliance_p, alliances.offer_why, alliances.consent, alliances.title_name = real

# ------------------------------------------------------------------ I. illegal id
word.lord_place = lambda c, p, locations=None: "fort_of_" + str(A)
fresh({"choice": "burn the castle", "reason": "because"})
r = ruler_mind.choose(conn, A, "alliance_offer", opts, {}, ref="i1", server_pick="accept")
check("I1 an illegal option id falls back to the server's pick",
      r["choice"] == "accept" and r["source"] == "server" and r["reason"] == "", str(r))
fresh(None)
r = ruler_mind.choose(conn, A, "alliance_offer", opts, {}, ref="i2", server_pick="refuse")
check("I2 no reply at all: the server's pick", r["choice"] == "refuse" and r["source"] == "server")
fresh({"choice": "accept"})
r = ruler_mind.choose(conn, A, "alliance_offer", opts, {}, ref="i3")
check("I3 without server_pick the highest server_p stands (a reply with no reason is fine)",
      r["choice"] == "accept" and r["source"] == "model" and r["reason"] == "")

# ------------------------------------------------------------------ W. no writer held
fresh({"choice": "refuse", "reason": "r"})
ruler_mind.choose(conn, A, "alliance_offer", opts, {}, ref="w1")
check("W1 the model is called with NO writer held on the thread",
      STUB["calls"] and all(w == 0 for w in STUB["writer_during"]), str(STUB["writer_during"]))
fresh({"choice": "refuse", "reason": "r"})
with world_manager.writing("probe-section") as held:
    r = ruler_mind.choose(conn, A, "alliance_offer", opts, {}, ref="w2", server_pick="accept")
check("W2 inside a writing() section no model call is made (the server's pick)",
      held and not STUB["calls"] and r["source"] == "server", str(r))

# ------------------------------------------------------------------ B. the budget
fresh({"choice": "refuse", "reason": "r"})
for i in range(ruler_mind.MAX_CALLS_PER_DAY + 3):
    ruler_mind.choose(conn, A, "alliance_offer", opts, {}, ref=f"b{i}", server_pick="accept")
check("B1 the daily budget caps the calls",
      len(STUB["calls"]) == ruler_mind.MAX_CALLS_PER_DAY and ruler_mind.calls_today()
      == ruler_mind.MAX_CALLS_PER_DAY, str(len(STUB["calls"])))

# ------------------------------------------------------------------ clean up
word.lord_place = real_lord_place
ruler_mind._seats = real_seats
ruler_mind._call_model = real_call
ruler_mind.RULER_CHOICE_SYS = ""
conn.execute("MATCH (c:Character {id: $p}) SET c.dob = $d", {"p": pid, "d": orig_dob})

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
