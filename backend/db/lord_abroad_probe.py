"""
lord_abroad_probe.py - the lord lodged at ANOTHER castle (visits epic D5 + R6, 11-05).

His bed stays at home (arrivals.book_player_guest_chamber books lodging, never SLEEPS_AT),
so post_engine.place_of_char / word.seat_of / span_engine._player_fort say HOME while
word.lord_place says the host castle. Everything that offers him PEOPLE must follow
lord_place; everything that is HIS (lands, seat, council) must stay home:

  A. _fort_here == host, _player_fort == home, _lord_abroad true; at home both agree.
  B. span_choice._find_fort_id and span_pursuits._lord_fort_id name the host fort.
  C. span league (_league_cids) and the pursuit target pool (_fort_souls of _lord_fort_id)
     hold host souls only - none of home's.
  D. petitions.daily sees him away (no roll); at home it does not say so.
  E. word._council_word does not summon him to the host's council; at home it does.
  F. span engagements: no council / moot wake while he is abroad.
  G. word.span_tell_due: HOUSEHOLD word is not told in person abroad.

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe lord_abroad_probe
"""
import contextlib
import io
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

import move_engine  # noqa: E402
import tick_engine  # noqa: E402
from db import (calendar_view as cv, council_session as cs, petitions,  # noqa: E402
                span_choice, span_engine, span_pursuits, word)
from db import drama_engine as de  # noqa: E402
from db import post_engine  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = m.conn
pid = span_engine.player_id(conn)
home = post_engine.place_of_char(conn, pid)
check("S0 the lord has a home fort", bool(pid and home), f"{pid} {home}")


def _forts():
    res = conn.execute("MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                       "RETURN f.id ORDER BY f.id")
    out = []
    while res.has_next():
        out.append(res.get_next()[0])
    return out


def _roster_cids(fort):
    try:
        return {r["cid"] for r in de._load_roster(conn, fort)}
    except Exception:
        return set()


host = None
host_n = -1
for f in _forts():
    if f == home:
        continue
    n = len(span_pursuits._fort_souls(conn, f))
    if n > host_n:
        host, host_n = f, n
check("S1 there is another castle with people in it", bool(host) and host_n > 0,
      f"{host} {host_n}")

home_souls = set(span_pursuits._fort_souls(conn, home)) - {pid}
host_souls = set(span_pursuits._fort_souls(conn, host)) - {pid}


def _go(fort):
    move_engine.place_player(fort, clear_pose=False, reason="lord_abroad_probe")


# --- A. at home -----------------------------------------------------------------
_go(home)
check("A0 at home _fort_here == _player_fort == home",
      span_engine._fort_here(conn, pid) == home == span_engine._player_fort(conn, pid),
      f"{span_engine._fort_here(conn, pid)} {span_engine._player_fort(conn, pid)}")
check("A0b at home he is not abroad", not span_engine._lord_abroad(conn, pid))

# --- lodge him at the host: the bed does NOT move ---------------------------------
_go(host)
check("A1 the bed stays home (seat_of)", word.seat_of(conn, pid) == home,
      str(word.seat_of(conn, pid)))
check("A2 lord_place is the host", word.lord_place(conn, pid) == host,
      str(word.lord_place(conn, pid)))
check("A3 _fort_here is the host", span_engine._fort_here(conn, pid) == host,
      str(span_engine._fort_here(conn, pid)))
check("A4 _player_fort stays HOME (his own lands/seat)",
      span_engine._player_fort(conn, pid) == home, str(span_engine._player_fort(conn, pid)))
check("A5 _lord_abroad", span_engine._lord_abroad(conn, pid))

# --- B/C. people --------------------------------------------------------------------
check("B1 span_choice._find_fort_id is the host",
      span_choice._find_fort_id(conn, None, pid) == host,
      str(span_choice._find_fort_id(conn, None, pid)))
check("B2 span_pursuits._lord_fort_id is the host",
      span_pursuits._lord_fort_id(conn, pid) == host,
      str(span_pursuits._lord_fort_id(conn, pid)))
pool = set(span_pursuits._fort_souls(conn, span_pursuits._lord_fort_id(conn, pid))) - {pid}
check("C1 the pursuit target pool is host souls, none of home's",
      pool == host_souls and not (pool & (home_souls - host_souls)),
      f"{len(pool)} vs host {len(host_souls)}")
now_min = word._now(conn)
league = set(span_engine._league_cids(conn, pid, now_min))
host_roster = _roster_cids(host)
home_roster = _roster_cids(home)
check("C2 the league holds no home soul",
      not (league & (home_roster - host_roster)) and not (league & (home_souls - host_souls)),
      str(sorted(league & home_souls)))
check("C3 the league is drawn from the host's roster",
      league <= host_roster, str(sorted(league - host_roster)))

# --- D. petitions ---------------------------------------------------------------------
def _daily_text(day):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        petitions.daily(conn, day)
    return buf.getvalue()


day = int(now_min) // 1440 + 400      # a fresh roll window
out_away = _daily_text(day)
# (visits P5: with a stand-in at home the roll is kept there; with none, no roll)
check("D1 petitions.daily sees him away from his hall",
      "away from his hall" in out_away, out_away[-200:])

# --- E. the council's word -------------------------------------------------------------
sent = []
_real_send, _real_gather = word.send_word, cs.gathering
_fake_g = {"id": "ev_fake_sitting", "room_id": "nowhere", "room_name": "council chamber",
           "abs_minute": now_min + 30, "open": False, "ends_abs": now_min + 120}
word.send_word = lambda *a, **k: sent.append(k) or "ev"
cs.gathering = lambda c, fort, n, lead_min=None: dict(_fake_g)
try:
    word._council_word(conn, pid, tick_engine._get_locations(), now_min)
    check("E1 the host's council does not summon him", not sent, str(sent))
    _go(home)
    sent.clear()
    word._council_word(conn, pid, tick_engine._get_locations(), now_min)
    check("E2 at home his own council still does (control)", len(sent) == 1, str(sent))
finally:
    word.send_word, cs.gathering = _real_send, _real_gather
_go(host)

# --- F. engagements ----------------------------------------------------------------------
import datetime  # noqa: E402
ctx = cv._Ctx(conn, pid)
kinds = set()
for i in range(0, 8):
    d = datetime.date.fromordinal(int(now_min) // 1440 + i)
    for e in span_engine._engagements_on(conn, ctx, d, int(now_min)):
        kinds.add(e["kind"])
check("F1 no council or moot wake while he is abroad",
      not (kinds & {"council", "moot"}), str(kinds))

# --- G. the span's servants --------------------------------------------------------------
told = word.span_tell_due(conn, now_min)
check("G1 span_tell_due tells no household word in person while he is abroad",
      all(t.get("kind") != "household" for t in told), str(told)[:200])

# back home, tidy
_go(home)
check("Z0 home again", word.lord_place(conn, pid) == home)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
