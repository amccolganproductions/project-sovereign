"""
Span 'toward you' ANSWER probe - the chronicle asks the lord how he took what a soul spent the
span on him; his answer moves the edges and picks the memory's outcome (user 11-04).

Pins:
  1. write_span_memories DEFERS the lord's memory of an asked pursuit (nothing written at finish).
  2. toward_answer applies once: the lord's and the actor's edges move by the stated amounts,
     the deferred memory is written with the outcome the answer chose; a second answer is
     refused ('answered') and moves nothing.
  3. 'pass' moves nothing; a dead actor's ask is refused ('they are dead'), no memory.
  4. An unknown key / choice is refused; a closed span's chronicle carries the public asks.
  5. settle_unanswered (the next begin) marks the open ones 'pass' and writes the middling
     memory (none for the dead); once-per-owner-per-span guard holds.

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe span_toward_answer_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import span_pursuits as sp  # noqa: E402
from db import span_engine as se  # noqa: E402
from db.span_tables import BAND_SUCCESS  # noqa: E402

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


db = kuzu.Database(world_paths.db_file())
conn = kuzu.Connection(db)


def rows(q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


se.ensure_schema(conn)
pid = se.player_id(conn)
cand = [r[0] for r in rows(
    "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false RETURN c.id ORDER BY c.id LIMIT 7")]
check("a lord and seven souls", bool(pid) and len(cand) == 7)
a, b, c, d, e, f, g = cand
cand_set = set(cand)


def edge(frm, to, kind):
    r = rows(f"MATCH (x:Character {{id:$a}})-[r:{kind}]->(y:Character {{id:$b}}) RETURN r.score",
             {"a": frm, "b": to})
    return int(r[0][0] or 0) if r else 0


def mems(cid):
    return [str(r[0] or "") for r in rows(
        "MATCH (c:Character {id:$c})-[:HAS_MEMORY]->(m:MemoryNode) RETURN m.subjective_summary",
        {"c": cid})]


def clamp(v):
    return max(-100, min(100, v))


def beat(actor, pur, day):
    return {"actor": actor, "actor_is_lord": False, "pursuit": pur, "actual_pursuit": pur,
            "target": pid, "band": BAND_SUCCESS, "day": day, "line": "x", "visible_to_lord": True,
            "skipped": False}


def make_span(sid, pairs):
    span = {"id": sid, "lord_id": pid, "start_day": 400000, "days": 7,
            "beat_log": [beat(x, p, i + 1) for i, (x, p) in enumerate(pairs)]}
    before = len(mems(pid))
    sp.write_span_memories(conn, pid, span, 400000 * 1440)
    span["toward_asks"] = sp.toward_lord_asks(conn, span)
    return span, before


def store(span):
    st = se.load(conn)
    st["history"] = [h for h in st["history"] if h.get("id") != span["id"]]
    st["history"].append({"id": span["id"], "dates": "x", "start_day": 400000, "days_done": 7,
                          "toward_asks": span["toward_asks"],
                          "mem_owners": list(span.get("memories_written") or [])})
    se.save(conn, st)


# --- SP1 ---
# beats per soul (user 11-04: the answer moves the actor's heart ONCE PER BEAT, by the pursuit table):
# a 3 flirt beats, b 2 befriend, c 2 proselytise, d 1, e 2 court
sp1, mem_before = make_span("SP1", [(a, "flirt_at_lord"), (b, "befriend"), (c, "proselytise"),
                                    (d, "win_favour"), (e, "court"), (a, "flirt_at_lord"),
                                    (b, "befriend"), (c, "proselytise"), (e, "court"),
                                    (a, "flirt_at_lord")])
check("1. five asks built", len(sp1["toward_asks"]) == 5, str(sp1["toward_asks"]))
check("1. the lord's memory of them is deferred (none written at finish)",
      len(mems(pid)) == mem_before)
check("1. the memory texts are kept for the answer",
      all(x.get("_mem") for x in sp1["toward_asks"] if x["pursuit"] != "court"))
check("1. court has no memory in the table", not [x for x in sp1["toward_asks"]
                                                  if x["pursuit"] == "court"][0].get("_mem"))
store(sp1)
ka, kb, kc, kd, ke = [f"SP1|{x}|{p}" for x, p in
                      ((a, "flirt_at_lord"), (b, "befriend"), (c, "proselytise"),
                       (d, "win_favour"), (e, "court"))]

# --- welcome (romantic) ---
lo, la = edge(pid, a, "OPINION_OF"), edge(pid, a, "ATTRACTION_TO")
ao, aa = edge(a, pid, "OPINION_OF"), edge(a, pid, "ATTRACTION_TO")
res = se.toward_answer(conn, ka, "welcome")
check("2. welcome ok, ask returned answered", res.get("ok") and res["ask"]["answered"] == "welcome"
      and not any(k.startswith("_") for k in res["ask"]), str(res))
_f = res["ask"].get("felt") or {}
check("2b. the answer says how they took it (a good line) and carries the moves as applied",
      res["ask"].get("felt_tone") == "good" and bool(res["ask"].get("felt_line"))
      and any(m["stat"] == "attraction" and m["moved"] > 0 for m in _f.get("moves") or [])
      and not (_f.get("yours") or []), str(res["ask"]))
# bf1107 G-SPAN-1 (user 11-06 'my outward regards stats are meant to be zeros'): the LORD's own
# regard never moves on an answer, whatever it is - only the actor's heart toward him does
check("2. the lord's own opinion / attraction toward the flirt DO NOT MOVE (his regard is zeros)",
      edge(pid, a, "OPINION_OF") == lo and edge(pid, a, "ATTRACTION_TO") == la)
check("2. the beat counts are stored on the asks (private), 3 for the flirt",
      [x for x in sp1["toward_asks"] if x["actor"] == a][0]["_beats"] == 3)
check("2. the actor's attraction +6 x 3 beats = +18 (flirt table, success); opinion untouched",
      edge(a, pid, "ATTRACTION_TO") == clamp(aa + 18) and edge(a, pid, "OPINION_OF") == ao,
      f"{aa} -> {edge(a, pid, 'ATTRACTION_TO')}")
m = [x for x in mems(pid) if "did not mind it" in x and "casting glances at me" in x]
check("2. the deferred memory is written, outcome 'good'", len(m) == 1 and len(mems(pid)) == mem_before + 1,
      f"{len(m)} {len(mems(pid))} vs {mem_before}; owners={sp1.get('memories_written')} "
      f"mem={sp1['toward_asks'][0].get('_mem')}")
# --- double answer ---
snap = (edge(pid, a, "OPINION_OF"), edge(a, pid, "OPINION_OF"), len(mems(pid)))
res2 = se.toward_answer(conn, ka, "rebuff")
check("2. a second answer is refused 'answered'", res2.get("ok") is False and res2.get("reason") == "answered",
      str(res2))
check("2. ... and moves nothing, writes nothing",
      snap == (edge(pid, a, "OPINION_OF"), edge(a, pid, "OPINION_OF"), len(mems(pid))))
check("2. the answer is stored", [x for x in se.chronicle(conn, "SP1")["chronicle"]["toward_asks"]
                                  if x["key"] == ka][0]["answered"] == "welcome")

# --- rebuff (friendly): no attraction, once-per-owner memory guard ---
lo, ao = edge(pid, b, "OPINION_OF"), edge(b, pid, "OPINION_OF")
la, aa = edge(pid, b, "ATTRACTION_TO"), edge(b, pid, "ATTRACTION_TO")
n_mem = len(mems(pid))
res = se.toward_answer(conn, kb, "rebuff")
check("2. rebuff ok", res.get("ok"), str(res))
check("2. lord's opinion UNMOVED (G-SPAN-1), actor's -2 x 2 beats = -4 (befriend failure); attraction untouched",
      edge(pid, b, "OPINION_OF") == lo and edge(b, pid, "OPINION_OF") == clamp(ao - 4)
      and edge(pid, b, "ATTRACTION_TO") == la and edge(b, pid, "ATTRACTION_TO") == aa)
check("2. each answered ask writes its own memory (once per ask, not once per owner: review 11-04)",
      len(mems(pid)) == n_mem + 1, f"{n_mem} -> {len(mems(pid))}")

# --- rebuff (romantic) attraction -5 / -2 ---
la, aa = edge(pid, e, "ATTRACTION_TO"), edge(e, pid, "ATTRACTION_TO")
se.toward_answer(conn, ke, "rebuff")
check("2. romantic rebuff: the lord's attraction UNMOVED (G-SPAN-1) / -4 x 2 beats = -8 (actor, the flirt's failure)",
      edge(pid, e, "ATTRACTION_TO") == la and edge(e, pid, "ATTRACTION_TO") == clamp(aa - 8))

# --- pass ---
lo, ao = edge(pid, c, "OPINION_OF"), edge(c, pid, "OPINION_OF")
res = se.toward_answer(conn, kc, "pass")
check("3. pass is neutral (user 11-05): neither the lord's edge nor the preacher's moves",
      res.get("ok") and edge(pid, c, "OPINION_OF") == lo
      and edge(c, pid, "OPINION_OF") == ao, f"{ao} -> {edge(c, pid, 'OPINION_OF')}")

# --- the amounts table, pure (no edges): per pursuit per answer, beats, short spans, the cap ---
def fx(pur, n, days, choice):
    return sorted(se._ask_effects({"pursuit": pur, "_beats": n, "_days": days})[choice])
check("T. befriend welcome 3 beats / 7d: actor opinion 18, trust 9; NO lord move (G-SPAN-1)",
      fx("befriend", 3, 7, "welcome") == [("actor", "opinion", 18), ("actor", "trust", 9)],
      str(fx("befriend", 3, 7, "welcome")))
check("T. no answer of any pursuit moves the lord's own regard (G-SPAN-1)",
      not [m for pur in ("befriend", "win_favour", "flirt", "flirt_at_lord", "court", "proselytise")
           for ch in ("welcome", "rebuff", "pass") for m in fx(pur, 2, 7, ch) if m[0] == "lord"])
check("T. befriend pass: nothing moves (neutral)", fx("befriend", 1, 7, "pass") == [])
check("T. win_favour welcome 1 beat: opinion 8 (esteem is judged by deeds, not moved here); rebuff nothing for the actor",
      [m for m in fx("win_favour", 1, 7, "welcome") if m[0] == "actor"] == [("actor", "opinion", 8)]
      and not [m for m in fx("win_favour", 2, 7, "rebuff") if m[0] == "actor"])
check("T. flirt welcome attraction 6 a beat, rebuff -4 a beat, pass nothing",
      ("actor", "attraction", 12) in fx("flirt", 2, 7, "welcome")
      and ("actor", "attraction", -8) in fx("court", 2, 7, "rebuff")
      and fx("flirt_at_lord", 2, 7, "pass") == [])
check("T. proselytise welcome +3 / rebuff -3 a beat",
      ("actor", "opinion", 6) in fx("proselytise", 2, 7, "welcome")
      and ("actor", "opinion", -6) in fx("proselytise", 2, 7, "rebuff"))
check("T. a 3-day span shrinks the amounts (scaled): befriend 2 beats opinion 3 x 2 = 6, trust 1 x 2 = 2",
      fx("befriend", 2, 3, "welcome")[:2] == [("actor", "opinion", 6), ("actor", "trust", 2)],
      str(fx("befriend", 2, 3, "welcome")))
check("T. the span cap (25) holds the total: 10 flirt beats -> 25",
      ("actor", "attraction", 25) in fx("flirt", 10, 7, "welcome"))

# --- dead actor ---
conn.execute("MATCH (x:Character {id:$a}) SET x.is_dead = true", {"a": d})
n_mem = len(mems(pid))
res = se.toward_answer(conn, kd, "welcome")
check("3. a dead actor's ask is refused 'they are dead'",
      res.get("ok") is False and res.get("reason") == "they are dead", str(res))
check("3. ... and nothing written", len(mems(pid)) == n_mem)

# --- refusals ---
check("4. unknown key refused", se.toward_answer(conn, "SP1|nobody|flirt", "welcome").get("ok") is False)
check("4. unknown choice refused", se.toward_answer(conn, kd, "yes").get("ok") is False)

# --- SP2: settle on next begin ---
sp2, mem_before = make_span("SP2", [(f, "befriend"), (g, "win_favour"), (d, "flirt")])
store(sp2)
st = se.load(conn)
# SP1's kd (the dead) is still open; SP2's three open
se.settle_unanswered(conn, st, 400010 * 1440)
se.save(conn, st)
h1 = [h for h in st["history"] if h["id"] == "SP1"][0]
h2 = [h for h in st["history"] if h["id"] == "SP2"][0]
check("5. every open ask settles as 'pass'",
      all(x["answered"] for x in h1["toward_asks"] + h2["toward_asks"]) and
      [x["answered"] for x in h2["toward_asks"]] == ["pass", "pass", "pass"],
      str([x["answered"] for x in h1["toward_asks"] + h2["toward_asks"]]))
settled = [x for x in mems(pid) if "it was well enough" in x]
check("5. one middling memory per living ask of SP2 (befriend + win_favour; the dead flirt none)",
      len(settled) == 1 and len(mems(pid)) == mem_before + 2, str(mems(pid)[-3:]))
st2 = se.load(conn)
before = len(mems(pid))
se.settle_unanswered(conn, st2, 400011 * 1440)
check("5. settling again writes nothing", len(mems(pid)) == before)

conn.close()
db.close()
print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
