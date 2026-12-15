"""Headless HTTP player-needs scenario — the lord's own bars and the line editor.

WHAT THIS PROVES, over real uvicorn with no browser:

  * boot switches the player's bars on ("[needs] player bars live") and every
    response that carries `needs` carries six levels, six bands and the
    editor's own state;
  * a CLEAN line is never touched — the editor makes no call at all, and the
    proof is the ABSENCE of any `[editor]` print for that turn (the project's
    read-the-logs law: grep for the tag that should not be there);
  * the cups that put the Drunk card on THIS lord (four, or six for a
    Drunkard — read from needs.py) mint it by the act lane's `drink` and flip
    `editor_active`;
  * with the card on, the parley / letter / motion lanes all run the editor
    and NEVER lose the typed line — a rejected, unchanged or failed edit still
    returns a non-empty line with the same bracket count. (The deed lane's
    editor step was RETIRED 2026-10-06 with the lord's free-text solo deed box;
    the cups used to be poured through POST /api/solo/act and now ride
    POST /api/act, the chip's own door.)
  * a night abed refills energy through player_needs.sleep_fill;
  * an emptied energy bar collapses the lord exactly ONCE (the arming flags in
    needs.player_body_check), and the narration rides out on /api/tick.

REAL LLM: the editor is a completion. With llama-server down the scenario still
runs its whole mechanical half under SOVEREIGN_NO_LLM and marks the prose
checks SKIPPED — it never starts llama itself.

TWO SERVER SESSIONS ON ONE WORLD COPY. Kuzu is single-writer: the energy bar
cannot be emptied from outside while uvicorn holds the lock, and no dev route
sets a need. So steps 1-7 run in session A, the world is closed cleanly, the
bar is staged to 1 point with a live anchor, and session B does the collapse.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\player_needs_scenario.py [backend_dir] [work_dir] [port]
"""
import os
import re
import sys
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph
from db import scenario_harness as sh

PASSED: List[str] = []
FAILED: List[str] = []
SKIPPED: List[str] = []
TABLE: List[tuple] = []          # (step, result, key numbers)
EDITOR_LINES: List[str] = []
NEEDS_LINES: List[str] = []

_EDITOR_TAG = "[editor]"
_BRACKET_RE = re.compile(r"\[[^\]]*\]")


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail else ""), flush=True)


def skip(name: str, why: str) -> None:
    SKIPPED.append(name)
    print(f"SKIPPED {name} — {why}", flush=True)


def llama_up() -> bool:
    """Is llama-server answering on :8080? We never start it."""
    for path in ("/health", "/v1/models"):
        try:
            req = urllib.request.Request("http://127.0.0.1:8080" + path,
                                         method="GET")
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            continue
    return False


class LogCursor:
    """Reads only what the server has printed SINCE the last mark.

    An absent print is the strongest evidence this project has, and it is only
    evidence if the window is the turn you are asking about.
    """

    def __init__(self, server):
        self.server = server
        self.n = 0
        self.mark()

    def mark(self) -> None:
        self.n = len(self.server.log_text().splitlines())

    def since(self) -> List[str]:
        return self.server.log_text().splitlines()[self.n:]


def _collect(lines) -> None:
    for l in lines:
        if _EDITOR_TAG in l and l not in EDITOR_LINES:
            EDITOR_LINES.append(l)
        if "[needs]" in l and l not in NEEDS_LINES:
            NEEDS_LINES.append(l)


def needs_of(resp) -> Optional[Dict[str, Any]]:
    return resp.get("needs") if isinstance(resp, dict) else None


def _levels_line(n) -> str:
    if not isinstance(n, dict):
        return "needs=None"
    lv = n.get("levels") or {}
    return " ".join(f"{k}={lv.get(k)}" for k in
                    ("hunger", "energy", "social", "ease", "love", "purpose"))


def _soul_to_bring(server) -> Optional[str]:
    """A living adult who is not the lord, found through /api/dev/who.

    2026-10-05: this used to ask `server.who("")` and take the first row. The
    route filters `lower(c.name) CONTAINS $q`, and Kuzu returns ZERO rows for
    CONTAINS '' (measured), so the empty query could never find anyone and the
    scenario refused to run on any world where the lord starts alone (the
    testbed). main.py is not ours to change, so ask for a name FRAGMENT instead:
    a vowel or a common consonant is in nearly every name. The route is
    `LIMIT 25` with no ORDER BY, so pick the pool's lowest cid rather than
    whichever row happened to come first.
    """
    for frag in ("e", "a", "o", "i", "u", "r", "n", "s", "l", "t"):
        try:
            souls = (server.who(frag) or {}).get("souls", [])
        except Exception as exc:
            print(f"[scenario] who({frag!r}) warning: {exc}", flush=True)
            continue
        pool = {}
        for row in souls:
            cid = row.get("cid") or row.get("id")
            if not cid or row.get("player") or "Player" in (row.get("roles") or []):
                continue
            pool[cid] = row
        # A child or an infant is no partner for a lord who is drinking.
        grown = {}
        for cid, row in pool.items():
            try:
                if int(str(row.get("dob") or "9999")[:4]) <= 1045:
                    grown[cid] = row
            except ValueError:
                continue
        pick = grown or pool
        if pick:
            cid = sorted(pick)[0]
            print(f"[scenario] who({frag!r}) -> {len(pool)} souls; bringing "
                  f"{pick[cid].get('name')} ({cid[:8]})", flush=True)
            return cid
    return None


def _drunk_threshold(world_dir: str) -> int:
    """How many cups in the window put the Drunk card on THIS lord.

    db/needs.py reads it per soul inside drink(): DRINK_STEPS (2, 4), or
    DRINK_STEPS_DRUNKARD (3, 6) for a lord whose sheet carries the Drunkard
    trait (visible, hidden, physical or a live temp card, via needs.sheet_for).
    The scenario used to hard-code four cups, which a Drunkard lord shrugs off.
    Read from the world copy while the server is DOWN (Kuzu is single-writer),
    the same way _stage_flat_energy does."""
    import kuzu
    db_path = os.path.join(world_dir, "world.kuzu")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    try:
        from db import schema as _schema
        _schema.ensure_migrations(conn)
        from db import drama_engine as _de
        from db import needs as _needs
        import player_needs as _pn
        cid = _pn.player_cid(conn)
        now = int(_de.now_abs(conn))
        traits = _needs.sheet_for(conn, cid, now).get("traits") or ()
        steps = (_needs.DRINK_STEPS_DRUNKARD if "Drunkard" in traits
                 else _needs.DRINK_STEPS)
        return int(steps[1])
    finally:
        conn.close()
        db.close()


def _stage_flat_energy(world_dir: str, points: int) -> Optional[int]:
    """Set the lord's energy bar to `points`, anchored at the CURRENT game
    minute, with the body's arming flags fresh. Server must be down.

    The anchor matters both ways: put it in the future and `level()` clamps
    elapsed to zero so the bar never falls; put it far in the past and the bar
    reads empty before the first tick, so the collapse fires on whatever
    request happens to look first instead of on the tick under test.
    """
    import kuzu
    db_path = os.path.join(world_dir, "world.kuzu")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    try:
        from db import schema as _schema
        _schema.ensure_migrations(conn)
        from db import drama_engine as _de
        import player_needs as _pn
        now = int(_de.now_abs(conn))
        cid = _pn.player_cid(conn)
        if not cid:
            return None
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.need_energy = $v, "
            "c.need_energy_at = $t, c.body_check_flags = ''",
            {"id": cid, "v": int(points), "t": now})
        return now
    finally:
        conn.close()
        db.close()


# ---------------------------------------------------------------------------


def main() -> None:
    backend_dir = (os.path.abspath(sys.argv[1])
                   if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) else _BACKEND)
    src_db = ph.resolve_src_db(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)
    if not os.path.exists(src_db):
        print(f"REFUSING to run: source world does not exist: {src_db}", flush=True)
        sys.exit(2)

    work_dir = (os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2]
                else os.path.abspath(os.path.join(os.path.dirname(__file__),
                                                  "player_needs_scenario_tmp")))
    port = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else None

    LLM = llama_up()
    print(f"[scenario] llama-server on :8080 is {'UP' if LLM else 'DOWN'} — "
          f"{'editor prose checks armed' if LLM else 'NO_LLM mode, prose checks SKIPPED'}",
          flush=True)

    # A clean copy, staged to mid-morning so no night door-bar or sleep
    # schedule interferes with a lord walking about drinking.
    sh.copy_world(src_db, work_dir)
    sh.stage_cypher(work_dir, [
        ("MATCH (g:GameState) SET g.current_time = $t", {"t": 10 * 60 + 30}),
        ("MATCH (g:GameState) SET g.current_mode = 'solo'", {}),
    ])

    # Read BEFORE the server boots (single-writer): the lord's own threshold.
    drunk_cups = _drunk_threshold(work_dir)

    partner_cid: Optional[str] = None
    brought_cid: Optional[str] = None     # set when the partner was fetched in
    cups_lines: List[str] = []

    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True,
                           no_llm=not LLM) as server:
        print("[scenario] session A booted, waiting for health...", flush=True)
        server.wait_healthy(timeout_s=240.0)
        if LLM:
            server.wait_llama(timeout_s=300.0)

        # ---------------------------------------------------------------
        # 1. The bars are live, and they ride out on the pulse
        # ---------------------------------------------------------------
        boot_log = server.log_text()
        _collect(boot_log.splitlines())
        live_print = "[needs] player bars live" in boot_log
        check("1a boot printed '[needs] player bars live'", live_print)

        server.room()   # populate placement once, as every scenario does
        cur = LogCursor(server)
        pulse = server.post("/api/idle/pulse", {})
        _collect(cur.since())
        n1 = needs_of(pulse)
        six = ("hunger", "energy", "social", "ease", "love", "purpose")
        lv1 = (n1 or {}).get("levels") or {}
        bd1 = (n1 or {}).get("bands") or {}
        check("1b the pulse carries the lord's six bars",
              isinstance(n1, dict) and all(k in lv1 for k in six)
              and all(k in bd1 for k in six),
              f"levels={lv1}")
        check("1c the editor is off on a sober, rested, fed lord",
              bool(n1) and n1.get("editor_active") is False,
              f"editor_active={(n1 or {}).get('editor_active')} "
              f"cards={(n1 or {}).get('cards')}")
        TABLE.append(("1 boot + pulse",
                      "PASS" if (live_print and n1) else "FAIL",
                      _levels_line(n1)))

        # ---------------------------------------------------------------
        # 2. A clean line is not touched, and the proof is an ABSENT print
        # ---------------------------------------------------------------
        npcs = [n for n in (server.room() or {}).get("npcs", []) if n.get("id")]
        if not npcs:
            # Nobody at the lord's elbow (the testbed starts him alone in his
            # solar): fetch a soul in.
            try:
                cid = _soul_to_bring(server)
                if cid:
                    server.get(f"/api/dev/bring/{cid}")
                    brought_cid = cid
                npcs = [n for n in (server.room() or {}).get("npcs", [])
                        if n.get("id")]
            except Exception as exc:
                print(f"[scenario] bring warning: {exc}", flush=True)
        if not npcs:
            print("REFUSING to run: no soul stands with the lord, so no parley "
                  "turn can be taken", flush=True)
            sys.exit(2)
        partner_cid = npcs[0]["id"]
        partner_name = npcs[0].get("name") or partner_cid[:8]
        print(f"[scenario] the lord speaks to {partner_name} ({partner_cid[:8]})",
              flush=True)

        clean_line = "Good morrow to you, and I trust the morning has been kind."
        cur.mark()
        r2 = server.post("/api/chat",
                         {"message": clean_line, "to_npc": partner_cid},
                         timeout=300.0)
        turn2 = cur.since()
        _collect(turn2)
        ed2 = [l for l in turn2 if _EDITOR_TAG in l]
        got2 = (r2 or {}).get("player_message")
        check("2a a clean line comes out exactly as typed", got2 == clean_line,
              f"typed={clean_line!r} returned={got2!r}")
        check("2b NO [editor] print for a sober turn (the absent print)",
              not ed2, f"found={ed2}")
        TABLE.append(("2 clean line",
                      "PASS" if (got2 == clean_line and not ed2) else "FAIL",
                      f"editor prints={len(ed2)}"))

        server.post("/api/parley/leave", {}, timeout=180.0)

        # ---------------------------------------------------------------
        # 3. Four cups by the act lane
        # ---------------------------------------------------------------
        # RE-POINTED 2026-10-06: the cups used to be poured as typed deeds through
        # POST /api/solo/act (the lord's free-text solo deed box, retired). The
        # chip's own door is POST /api/act {act: drink} - the same needs.drink
        # count, the same Tipsy / Drunk steps - and the lord's bars are read back
        # off the HUD's own fetch (/api/player/hud), which carries `needs`.
        # As many cups as put the Drunk card on THIS lord (needs.DRINK_STEPS,
        # or the dearer DRINK_STEPS_DRUNKARD for a Drunkard), not a hard-coded
        # four: a Drunkard lord is only Tipsy at four.
        print(f"[scenario] this lord goes Drunk at {drunk_cups} cups "
              f"(needs.py's own steps)", flush=True)
        needs_seen = 0
        n3 = None
        for i in range(1, drunk_cups + 1):
            cur.mark()
            r = server.post("/api/act", {"act": "drink"}, timeout=300.0)
            lines = cur.since()
            _collect(lines)
            cups_lines.extend(l for l in lines if "[act] drink" in l)
            n3 = needs_of(server.get("/api/player/hud"))
            if isinstance(n3, dict):
                needs_seen += 1
            print(f"[scenario] cup {i}: ok={(r or {}).get('ok')} "
                  f"cards={(n3 or {}).get('cards')} "
                  f"editor_active={(n3 or {}).get('editor_active')} "
                  f"{_levels_line(n3)}", flush=True)

        check("3a every cup left the lord's bars readable on the HUD fetch",
              needs_seen == drunk_cups, f"{needs_seen}/{drunk_cups}")
        cards3 = (n3 or {}).get("cards") or []
        strong3 = (n3 or {}).get("editor_cards") or []
        drunk = "Drunk" in cards3
        check(f"3b {drunk_cups} cups put the Drunk card on the lord", drunk,
              f"cards={cards3}")
        check("3c Drunk turns the editor on", bool(n3) and n3.get("editor_active") is True,
              f"editor_active={(n3 or {}).get('editor_active')}")
        check("3d Drunk is named in editor_cards", "Drunk" in strong3,
              f"editor_cards={strong3}")
        window = ""
        for l in cups_lines:
            m = re.search(r"cups=(\d+)", l)
            if m:
                window = m.group(1)
        TABLE.append((f"3 {drunk_cups} cups",
                      "PASS" if drunk else "FAIL",
                      f"cups in window={window or '?'} cards={cards3}"))

        # ---------------------------------------------------------------
        # 4. The editor on the parley
        # ---------------------------------------------------------------
        gesture_line = ("Well met, and gladly — *lifts a hand in greeting* — "
                        "sit with me a while and tell me how the day has gone.")
        if brought_cid and brought_cid == partner_cid:
            # A soul fetched in by /api/dev/bring is nobody's guest: the cups
            # above spent ~40 game minutes, and by then the castle pass had
            # walked him back to his post ("[chat-door] ... target=absent",
            # the line a solo deed, so no parley and no editor — the testbed's
            # 4c failure, 2026-10-05). Fetch him in again before the parley.
            try:
                server.get(f"/api/dev/bring/{brought_cid}")
            except Exception as exc:
                print(f"[scenario] re-bring warning: {exc}", flush=True)
        cur.mark()
        r4 = server.post("/api/chat",
                         {"message": gesture_line, "to_npc": partner_cid},
                         timeout=300.0)
        turn4 = cur.since()
        _collect(turn4)
        ed4 = [l for l in turn4 if _EDITOR_TAG in l]
        got4 = (r4 or {}).get("player_message")
        print("\n--- step 4, for a human to read ---", flush=True)
        print(f"  TYPED   : {gesture_line}", flush=True)
        print(f"  RETURNED: {got4}", flush=True)
        print(f"  editor  : {ed4 or '<no editor print>'}\n", flush=True)

        check("4a the turn returned a non-empty spoken line",
              isinstance(got4, str) and bool(got4.strip()),
              f"returned={got4!r}")
        check("4b the line kept its bracket count",
              isinstance(got4, str)
              and len(_BRACKET_RE.findall(got4)) == len(_BRACKET_RE.findall(gesture_line)),
              f"typed={len(_BRACKET_RE.findall(gesture_line))} "
              f"returned={len(_BRACKET_RE.findall(got4 or ''))}")
        verdict4 = "no editor print"
        if ed4:
            joined = " | ".join(ed4)
            for word in ("changed", "unchanged", "rejected", "failed"):
                if word in joined:
                    verdict4 = word
                    break
        if LLM:
            spoke = isinstance(got4, str) and got4.strip() != gesture_line.strip()
            check("4c the editor sat on the drunk lord's tongue "
                  "(line differs, or the editor said why it declined)",
                  spoke or bool(ed4),
                  f"differs={spoke} editor={ed4}")
            print(f"[scenario] the editor's verdict on the parley line: {verdict4}",
                  flush=True)
        else:
            skip("4c editor prose on the parley line", "llama-server is down")
        TABLE.append(("4 editor / parley",
                      "PASS" if isinstance(got4, str) and got4.strip() else "FAIL",
                      f"verdict={verdict4}"))

        server.post("/api/parley/leave", {}, timeout=180.0)

        # ---------------------------------------------------------------
        # 5. (retired) The editor on a deed
        # ---------------------------------------------------------------
        # RETIRED 2026-10-06 (user decision): this step typed a deed into POST
        # /api/solo/act and read back `display_message` / `edited_from`. The
        # lord's free-text solo deed box is gone, so there is no deed line for
        # the editor to rewrite (line_editor's 'deed' channel has no caller).
        # The editor is still exercised on the parley (4), the letter and the
        # council motion (6).

        # ---------------------------------------------------------------
        # 6. The letter and the motion
        # ---------------------------------------------------------------
        letter_row = "-"
        try:
            recips = (server.get("/api/letter/recipients") or {}).get("recipients", [])
        except Exception as exc:
            recips = []
            print(f"[scenario] recipients warning: {exc}", flush=True)
        if recips:
            to = recips[0]
            cur.mark()
            r6 = server.post("/api/letter/send", {
                "recipient_cid": to["cid"],
                "body": ("I send you my greeting, and ask that you come to me "
                         "before the week is out; there is a matter of the "
                         "household I would put to you in person."),
                "intent": "news"}, timeout=300.0)
            _collect(cur.since())
            body6 = (r6 or {}).get("body")
            ed_flag6 = (r6 or {}).get("edited")
            check("6a the letter sealed with a non-empty body",
                  isinstance(body6, str) and bool(body6.strip()),
                  f"body={str(body6)[:60]!r}")
            check("6b the letter reports `edited` as a bool",
                  isinstance(ed_flag6, bool), f"edited={ed_flag6!r}")
            letter_row = f"to {to.get('name')}, edited={ed_flag6}"
        else:
            skip("6a/6b the letter", "no recipient is reachable in this world")

        motion_row = "-"
        conv = None
        try:
            conv = server.post("/api/council/convene", {"force": True},
                               timeout=300.0)
        except Exception as exc:
            print(f"[scenario] convene refused: {exc}", flush=True)
        if isinstance(conv, dict) and conv.get("convened") is not False:
            cur.mark()
            r6b = server.post("/api/council/motion", {
                "text": ("I move that the household set aside a tenth of the "
                         "winter stores against a lean spring.")}, timeout=300.0)
            _collect(cur.since())
            motion6 = (r6b or {}).get("motion")
            ed_flag6b = (r6b or {}).get("edited")
            check("6c the motion stands on the floor, non-empty",
                  isinstance(motion6, str) and bool(motion6.strip()),
                  f"motion={str(motion6)[:60]!r}")
            check("6d the motion reports `edited` as a bool",
                  isinstance(ed_flag6b, bool), f"edited={ed_flag6b!r}")
            motion_row = f"edited={ed_flag6b}"
            try:
                server.post("/api/council/adjourn", {}, timeout=180.0)
            except Exception as exc:
                print(f"[scenario] adjourn warning: {exc}", flush=True)
        else:
            skip("6c/6d the motion", "no council could be seated in this world")
        TABLE.append(("6 letter + motion", "PASS" if not FAILED else "SEE ABOVE",
                      f"letter: {letter_row}; motion: {motion_row}"))

        # ---------------------------------------------------------------
        # 7. A night abed
        # ---------------------------------------------------------------
        try:
            server.post("/api/parley/leave", {}, timeout=180.0)
        except Exception:
            pass
        pre = needs_of(server.tick(1)) or {}
        e_before = (pre.get("levels") or {}).get("energy")
        # ~8h ahead of the staged 10:30 opening, wall-clocked forward by the
        # deeds: 23:00 is a night in any case, and end-scene clamps anything
        # that is not.
        r7 = server.post("/api/end-scene", {"wake_minute": 8 * 60}, timeout=300.0)
        _collect(server.log_text().splitlines())
        n7 = needs_of(r7)
        e_after = ((n7 or {}).get("levels") or {}).get("energy")
        check("7a the sleep reply carries the lord's bars", isinstance(n7, dict),
              f"needs={n7}")
        rose = (isinstance(e_before, (int, float))
                and isinstance(e_after, (int, float)) and e_after > e_before)
        check("7b a night abed put energy back", rose,
              f"energy {e_before} -> {e_after}")
        TABLE.append(("7 sleep", "PASS" if rose else "FAIL",
                      f"energy {e_before} -> {e_after}"))

    print("[scenario] session A closed; staging an emptied energy bar...",
          flush=True)

    # -------------------------------------------------------------------
    # 8. The body gives out — exactly once
    # -------------------------------------------------------------------
    anchor = _stage_flat_energy(work_dir, 1)
    print(f"[scenario] energy staged to 1 at game minute {anchor}", flush=True)

    collapse_line = None
    try:
        from db import needs as _needs_const
        collapse_line = getattr(_needs_const, "_COLLAPSE_LINE", "Your legs go from under you")
    except Exception:
        collapse_line = "Your legs go from under you"

    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True,
                           no_llm=not LLM) as server:
        server.wait_healthy(timeout_s=240.0)
        cur = LogCursor(server)
        server.room()

        seen: List[str] = []
        forced_seen: List[Any] = []
        for i in range(1, 4):     # the crossing tick, then two more
            t = server.tick(120)
            evs = [str(e) for e in (t.get("events") or [])]
            hits = [e for e in evs if collapse_line[:40] in e]
            seen.extend(hits)
            n8 = needs_of(t)
            f8 = (n8 or {}).get("forced")
            if f8:
                forced_seen.append(f8)
            print(f"[scenario] tick {i}: collapse events={len(hits)} "
                  f"forced={f8} {_levels_line(n8)}", flush=True)
        lines8 = cur.since()
        _collect(lines8)
        prints8 = [l for l in lines8 if "the lord collapses" in l]

        check("8a the lord collapsed, and the narration rode out on /api/tick",
              len(seen) >= 1, f"events={seen}")
        check("8b the collapse fired EXACTLY ONCE across three ticks",
              len(seen) == 1 and len(prints8) == 1,
              f"events={len(seen)} log prints={len(prints8)}")
        # `forced` is the hours the body took out of the lord's hands, for the
        # CLIENT to spend: the payload builder may not advance the clock.
        check("8c the payload named the forced hours exactly once",
              len(forced_seen) == 1
              and (forced_seen[0] or {}).get("kind") == "collapse"
              and int((forced_seen[0] or {}).get("minutes") or 0) > 0,
              f"forced={forced_seen}")
        TABLE.append(("8 collapse",
                      "PASS" if (len(seen) == 1 and len(prints8) == 1) else "FAIL",
                      f"events={len(seen)} log prints={len(prints8)} "
                      f"forced={forced_seen}"))

        if FAILED:
            print(f"\n[DIAGNOSIS] log tail:\n{server._log_tail(60)}", flush=True)

    # -------------------------------------------------------------------
    print("\n================ PLAYER NEEDS SCENARIO ================", flush=True)
    print(f"{'STEP':<20} {'RESULT':<8} KEY NUMBERS", flush=True)
    for step, result, nums in TABLE:
        print(f"{step:<20} {result:<8} {nums}", flush=True)
    print("=" * 55, flush=True)

    print(f"\n[editor] lines the run produced ({len(EDITOR_LINES)}):", flush=True)
    for l in EDITOR_LINES:
        print("  " + l, flush=True)
    if not EDITOR_LINES:
        print("  <none>", flush=True)

    print(f"\n[needs] lines the run produced ({len(NEEDS_LINES)}):", flush=True)
    for l in NEEDS_LINES:
        print("  " + l, flush=True)

    print(f"\nllama-server: {'UP' if LLM else 'DOWN'}", flush=True)
    print(f"{len(PASSED)} passed, {len(FAILED)} failed, {len(SKIPPED)} skipped",
          flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
