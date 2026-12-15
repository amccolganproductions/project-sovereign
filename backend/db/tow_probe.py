"""The tow — a page bringing a fetched soul home, and who owns her feet.

THE BUG THIS PINS (live play, the lady summoned to the solar). The lord bade
his page fetch Lady Sarra. The page found her, she said "I shall attend him",
and three lanes then had opinions about her feet at once:

  * her own RESOLVE armed a goto to the solar (instant, mechanical),
  * the summons ACCEPT armed a follow on the page (pulses later, via the LLM
    actor lane), and
  * the page's search lane held `trailer_cid` naming her.

`trailer_cid` lives on the SEEKER's note; the tail lives on the TRAILER's.
_begin_goto pops HER `follow` and nothing ever cleared HIS pointer, so the
page went on believing he had her in hand. She reached the solar under her own
power, and the page's next step TELEPORTED her back out of it. A barred door
finally killed the phantom tail, her standing summons order re-armed, and she
walked in a second time. The lord watched her arrive, leave, and arrive.

So the carry is only honoured while BOTH halves agree, and a tail that merely
LAGS is skipped rather than killed — _advance_follows owns that leash.

Runs on a COPY of the world (never the live file), no LLM, no server:
    backend\\.venv\\Scripts\\python.exe backend\\db\\tow_probe.py
Optionally SOVEREIGN_PROBE_SRC_DB points at a different world.kuzu.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import follow_probe as fp   # noqa: E402  (fixtures + SRC_DB)

# run_probe.ps1 hands every probe its throwaway copy as SOVEREIGN_WORLD_DIR,
# but the fixtures borrowed above read SOVEREIGN_PROBE_SRC_DB and otherwise
# fall back to a `worlds/legacy` that most checkouts do not have. Honour both,
# so this runs under the wrapper as well as by hand.
if not os.environ.get("SOVEREIGN_PROBE_SRC_DB") \
        and os.environ.get("SOVEREIGN_WORLD_DIR"):
    fp.SRC_DB = os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def main():
    print(f"source world: {fp.SRC_DB}")
    db, conn = fp.open_world(fp.fresh_world("tow"))
    try:
        locations = fp.wire(conn)
        from db import drama_engine as de
        from db import idle_engine as ie

        pid, fort = fp.world_ids(conn)
        roster = de._load_roster(conn, fort)
        a_m, b_m = fp.enriched_pair(conn, fort, roster)
        PAGE, LADY = a_m["cid"], b_m["cid"]
        chain = fp.fort_room_chain(conn, fort, want=5)
        check("substrate: a 5-room chain exists in the fort",
              bool(chain) and len(chain) >= 5)
        if not chain or len(chain) < 5:
            raise SystemExit("no usable room chain — wrong world?")
        R0, R1, R2, R3, R4 = chain[:5]

        fp.set_clock(conn, 600)      # midday: no night bars on the doors
        now = de.now_abs(conn)
        events = []

        def arm(page_room, lady_room):
            """The page hunting the lord at R4 with the lady in tow."""
            ie._notes.clear()
            locations.clear()
            locations[pid] = R4
            locations[PAGE] = page_room
            locations[LADY] = lady_room
            ie._begin_follow(conn, fort, LADY, b_m["name"],
                             {"cid": PAGE, "name": a_m["name"]},
                             locations, roster, pid, events, now,
                             reason="summons", on_lost="goto")
            locations[LADY] = lady_room    # arming the tail moves nobody
            ie._begin_search(conn, fort, PAGE, a_m["name"],
                             {"cid": pid, "name": "the lord",
                              "is_player": True},
                             {"opening": None, "trailer_cid": LADY,
                              "trailer_name": b_m["name"]},
                             locations, roster, pid, events, now)

        def step(t):
            ie._advance_searches(conn, fort, locations, roster, pid, events, t)

        # --- 1. ONE MOVER CARRIES THE PARTY (the behaviour to PRESERVE) ----
        arm(R0, R0)
        step(now + 1)
        moved_to = locations[PAGE]
        check("carry: the page stepped off toward the lord", moved_to != R0)
        check("carry: a true tail at his shoulder is carried with him",
              locations[LADY] == moved_to)

        # --- 2. THE YANK ---------------------------------------------------
        arm(R0, R0)
        ie._begin_goto(conn, fort, LADY, b_m["name"], R4, "the lord's solar",
                       locations, now)
        locations[LADY] = R4         # she walked her own way and ARRIVED
        check("yank: her goto really did cut the tail",
              not (ie._notes.get(LADY) or {}).get("follow"))
        step(now + 1)
        check("yank: the page still stepped", locations[PAGE] != R0)
        check("yank: she is NOT dragged out of the room she reached",
              locations[LADY] == R4)
        check("yank: the stale pointer is forgotten",
              not (ie._notes[PAGE].get("search") or {}).get("trailer_cid"))

        # --- 3. A REAL TAIL THAT MERELY LAGS IS NOT KILLED -----------------
        # One hop BEHIND him: warm enough for a true tail, but not his own
        # square. Carrying her from there would be a teleport; ending her
        # tail would steal the follow lane's job.
        arm(R1, R0)
        check("lag: the tail armed for real (not routed to a hunt)",
              bool((ie._notes.get(LADY) or {}).get("follow")))
        step(now + 1)
        check("lag: the page stepped on", locations[PAGE] != R1)
        check("lag: a lagging tail is NOT teleported to him",
              locations[LADY] == R0)
        check("lag: ...and her tail is left alive for the follow lane",
              bool((ie._notes.get(LADY) or {}).get("follow")))
        check("lag: ...and he still believes he leads her",
              (ie._notes[PAGE].get("search") or {}).get("trailer_cid") == LADY)

        # --- 4. SHE REJOINS HIM AND THE CARRY RESUMES ----------------------
        locations[LADY] = locations[PAGE]
        step(now + 2)
        check("rejoin: once at his shoulder again she is carried",
              locations[LADY] == locations[PAGE])
    finally:
        fp.close_world(db, conn)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
