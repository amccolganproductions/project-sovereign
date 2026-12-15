"""
Span 'toward you' probe - the chronicle tells the lord who spent the span on HIM, and how it went.

THE ASK (user 11-04): "in the results page, can you show if anyone else's choices picked me
and the results of their actions?" The household's pursuits already resolve with the lord as
their object (flirt_at_lord, befriend, win_favour, petition, ...), but the chronicle told only
the success lines, in the House list, and never how it went.

Pins:
  1. toward_lord_lines gives one line per (soul, pursuit) aimed at the lord, the net of its
     beats worded (very well / well / mixed / came to little / badly), in day order.
  2. A secret pursuit (undermine) is told only when found out (visible_to_lord).
  3. A beat aimed at someone else, or by the lord himself, is not on it.
  4. build_chronicle_sections leaves those beats out of House (no telling twice), and keeps
     the other house lines.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe span_toward_you_probe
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
from db.span_tables import (BAND_TRIUMPH, BAND_SUCCESS, BAND_MIXED,  # noqa: E402
                            BAND_FAILURE, BAND_DISASTER)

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


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id LIMIT 1")[0][0]
others = [r[0] for r in rows(
    "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false RETURN c.id ORDER BY c.id LIMIT 4")]
check("a lord and four souls", bool(pid) and len(others) == 4)
a, b, c, d = others


def beat(actor, pur, target, band, day, visible=True, line="a line"):
    return {"actor": actor, "actor_is_lord": actor == pid, "pursuit": pur,
            "actual_pursuit": pur, "target": target, "band": band, "day": day,
            "line": line, "visible_to_lord": visible, "skipped": False}


span = {"lord_id": pid, "beat_log": [
    beat(a, "flirt_at_lord", pid, BAND_TRIUMPH, 2, line="A sought your company."),
    beat(a, "flirt_at_lord", pid, BAND_SUCCESS, 9, line="A sought your company."),
    beat(b, "win_favour", pid, BAND_FAILURE, 3, line=""),
    beat(c, "undermine", pid, BAND_SUCCESS, 4, visible=False, line=""),
    beat(d, "undermine", pid, BAND_DISASTER, 5, visible=True, line="D was found sowing tales."),
    beat(b, "befriend", c, BAND_SUCCESS, 6, line="B spent the days winning C's regard."),
    beat(pid, "befriend", a, BAND_SUCCESS, 1, line="You won A's regard."),
    beat(c, "petition", pid, BAND_MIXED, 7, line="C waits on you with a petition."),
]}
lines = sp.toward_lord_lines(conn, span)
print("  lines:", lines)
check("1. askable groups (flirt, win_favour) leave the lines: petition + found-out undermine stay",
      len(lines) == 2, str(lines))
check("1. a mixed beat reads 'mixed fortune'",
      any("petition" in l and "mixed fortune" in l for l in lines))
check("1. nothing of the askable ones told", not any("flirted" in l or "favour" in l for l in lines))
asks = sp.toward_lord_asks(conn, {**span, "id": "S1"})
check("1. two asks, in day order, keyed span|actor|pursuit",
      [x["key"] for x in asks] == [f"S1|{a}|flirt_at_lord", f"S1|{b}|win_favour"], str(asks))
check("1. an ask has no outcome clause",
      asks and asks[0]["line"].endswith("flirted with you.") and "went" not in asks[0]["line"])
check("1. the flirt ask labels", [c["label"] for c in asks[0]["choices"]] ==
      ["I welcomed it", "I let it pass", "I turned it aside"])
check("1. the favour ask labels", [c["label"] for c in asks[1]["choices"]] ==
      ["I warmed to them", "Civil, no more", "I kept them at a distance"])
check("1. unanswered", all(x["answered"] is None for x in asks))
check("2. an undiscovered undermine is not told",
      sum("sowing tales" in l for l in lines) == 1)
check("2. a found-out undermine is told, with no outcome",
      any(l.endswith("sowing tales against you.") for l in lines))
check("3. nothing aimed elsewhere, nothing of the lord's",
      not any("regard" in l for l in lines))

secs = sp.build_chronicle_sections(span)
house = secs.get("house") or []
check("4. House keeps the line aimed at someone else",
      "B spent the days winning C's regard." in house, str(house))
check("4. House no longer tells the beats aimed at the lord",
      not any(x in house for x in ("A sought your company.", "C waits on you with a petition.",
                                   "D was found sowing tales.")), str(house))
check("4. the lord's own line stays in Pursuits", "You won A's regard." in (secs.get("pursuits") or []))

check("no lord, no lines", sp.toward_lord_lines(conn, {"beat_log": span["beat_log"]}) == [])

# bf1105 (debug): the House lines carry the feelings their beats moved, both ways
hb = beat(b, "befriend", c, BAND_SUCCESS, 6, line="B spent the days winning C's regard.")
hb["pair"] = [[c, b, "opinion", 6], [b, c, "opinion", 3]]
hl = sp.chronicle_house_lines(conn, {"lord_id": pid, "beat_log": [hb, beat(pid, "befriend", a, BAND_SUCCESS, 1)]})
check("5. a House line carries its two-way feelings (debug)",
      len(hl) == 1 and hl[0]["line"] == hb["line"]
      and sorted(m["delta"] for m in hl[0]["pair"]) == [3, 6], str(hl))
pe_edges = sp._pair_edges(pid, [[b, c, "opinion", 2], [b, c, "opinion", 1], [pid, a, "opinion", 4]])
check("5. pair edges net per (from, to, stat) and leave the lord out",
      pe_edges == [[b, c, "opinion", 3]], str(pe_edges))

conn.close()
db.close()
print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
