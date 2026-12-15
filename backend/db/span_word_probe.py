"""
Span word probe - in a Span the servants tell the lord the day's news, and say who told it.

THE ASK (user 11-04): "servants or people usually come up to the player to tell of news, but
that doesn't happen during a span... assume that the servants ARE telling the player news, and
that can pop up as a line on the span window as it happens" - "make sure the line is clickable
... mention who told the player too, so we maintain the chain of who told who". Before this the
day step's deliver_pass only staged a walk-up the suspended idle engine never walked: the word
sat 'carrying' until the span was over.

Pins:
  1. word.span_tell_due tells due household word: it is 'delivered', by the bearer (the named
     bearer, else the seat's steward), the lord's journal holds it, and the entry names the
     teller, carries the rendered facts, the kind, the ev id and the deed id.
  2. Word whose day has not come is not told; far word is never told this way.
  3. Word already 'carrying' (a walk-up staged that never came) is told too.
  4. A second call tells nothing again.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe span_word_probe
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


conn = main.conn
pid = word._player(conn)
seat = word.seat_of(conn, pid)
steward = word.steward_of(conn, seat)
check("a lord, his seat and a steward", bool(pid and seat and steward), f"{pid} {seat} {steward}")
now = word._now(conn)


def state(ev):
    return ((word._load(conn, ev) or {}).get("word") or {}).get("state")


ev_due = word.send_word(conn, facts=["The miller's wheel has broken at the river."], subjects=[],
                        origin_id=seat, scope=word.HOUSEHOLD, kind="probe_news",
                        at_minute=now - 30)
ev_later = word.send_word(conn, facts=["A cart is expected from the coast."], subjects=[],
                          origin_id=seat, scope=word.HOUSEHOLD, kind="probe_later",
                          at_minute=now + 3 * 1440)
ev_carry = word.send_word(conn, facts=["The well in the yard runs low."], subjects=[],
                          origin_id=seat, scope=word.HOUSEHOLD, kind="probe_carry",
                          at_minute=now - 60)
check("the words were recorded", bool(ev_due and ev_later and ev_carry), f"{ev_due} {ev_later} {ev_carry}")
if ev_carry:
    word._set_state(conn, ev_carry, "carrying", carrier=steward, carry_min=now - 50)

told = word.span_tell_due(conn, now)
by_ev = {t["ev_id"]: t for t in told}
print("  told:", [t["text"] for t in told])

t = by_ev.get(ev_due)
check("1. due household word is told", t is not None and state(ev_due) == "delivered", str(state(ev_due)))
if t:
    check("1. the teller is the steward, named in the line",
          t["teller_cid"] == steward and t["teller"] and t["text"].startswith(t["teller"][:1].upper()) and "brings you word" in t["text"],
          str(t))
    check("1. the facts, kind and ev id ride the entry",
          any("miller" in f for f in t["facts"]) and t["kind"] == "probe_news" and t["ev_id"] == ev_due)
    det = word._load(conn, ev_due) or {}
    check("1. the word records who told it", (det.get("word") or {}).get("by") == steward)
    jr = main.conn.execute(
        "MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary",
        {"id": f"mem_j_{pid}_word_{ev_due}"})
    jtext = jr.get_next()[0] if jr.has_next() else ""
    check("1. the lord's journal holds it, naming who brought it",
          "miller" in (jtext or "") and "brought me word" in (jtext or ""), repr(jtext))
check("2. word whose day has not come is not told", ev_later not in by_ev and state(ev_later) == "pending",
      str(state(ev_later)))
check("3. word left 'carrying' is told too", ev_carry in by_ev and state(ev_carry) == "delivered",
      str(state(ev_carry)))
again = word.span_tell_due(conn, now)
check("4. a second call tells nothing again", not any(x["ev_id"] in (ev_due, ev_carry) for x in again),
      str([x["ev_id"] for x in again]))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
