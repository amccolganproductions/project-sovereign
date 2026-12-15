"""
shire_court_turn_probe.py - the SHIRE's hearing endpoints with the model UP, on
a fake model (Crimes & Punishment C7).

shire_probe proves the institution (the sheriff, the vote, the C0 rule, the
summons, the kin) with no server. This probe drives the three endpoints the
client reaches it by, in-process, against a fake client that records every
request - the moot_court_turn_probe's twin:

  * /api/shire/convene refuses from anywhere but the county town's Town Hall,
    and from there opens a COURT-mode register with NO judge, the sheriff in
    the chair;
  * /api/moot/proceed (the same queue) pops chair -> accuser -> accused ->
    witnesses, each a role directive on the VOLATILE side;
  * the state names the lord's part (doomsman / accuser) and offers VOTE chips
    only once the matter is heard; a non-doomsman may only hear the house;
  * /api/shire/doom: the doomsmen vote, the sheriff pronounces (fixed
    narration), the accused answers the doom, the next matter is called and,
    the docket spent, the sheriff rises the court;
  * /api/room's `shire` field offers the sitting in the Town Hall.

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe shire_court_turn_probe
"""
import datetime
import json
import os
import sys
import threading
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import moot_prompts as mpr  # noqa: E402
import parley_session as ps  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import probe_harness  # noqa: E402
from db import shire_probe as sp  # noqa: E402
from db import shire_session as ss  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


probe_harness.assert_single_identity()
conn = main.conn


def set_abs(m):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(m) // 1440),
                  "t": int(m) % 1440})


class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _Resp:
    def __init__(self, content):
        self.choices = [types.SimpleNamespace(message=_Msg(content))]
        self.usage = None


class FakeClient:
    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []
        self.n = 0
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        msgs = kw.get("messages") or []
        if kw.get("max_tokens") != 900:
            raise RuntimeError("no model in a probe")
        with self.lock:
            self.n += 1
            n = self.n
            self.calls.append({"sys": (msgs[0]["content"] if msgs else ""),
                               "user": (msgs[1]["content"]
                                        if len(msgs) > 1 else ""),
                               "kw": kw})
        body = {"thought": "probe", "action": "",
                "speech": f"A plain court line number {n}, said in full.",
                "stated_facts": {}, "whisper": False, "leave_room": False}
        return _Resp(json.dumps(body))


# --- stage a quarter day in the county town's Town Hall -----------------------
pid, county, hall, gate, ROOM = sp._fixture(conn)
if not (pid and county and hall):
    print("SKIP: no county with a town to hold a shire in")
    sys.exit(0)
pid_row = probe_harness.rows(
    conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
          "RETURN p.id ORDER BY p.id")
# the cast are the enriched souls of the player's own keep (the moot probe's
# pattern): they are walked into the Town Hall below by the location mirror
residents = [r[0] for r in probe_harness.rows(conn, """
    MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)
          <-[:LOCATED_IN]-(c:Character)
    WHERE f.type = 'Fortification' AND b.type = 'Structure'
      AND coalesce(c.is_dead, false) = false
      AND coalesce(c.is_placeholder, false) = false
      AND NOT 'Player' IN c.roles
    RETURN DISTINCT c.id ORDER BY c.id""")]
if len(residents) < 7:
    print("SKIP: too few enriched residents in the world to stage a shire")
    sys.exit(0)
ACC1, ACC2, ACCUSER, WIT, D1, D2, D3 = residents[:7]
for c in (ACC1, ACC2, D1, D2, D3):
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_noble = true",
                 {"id": c})
sheriff = ss.sheriff_of(conn, county)
today = sp._today_ord(conn)
q_day = next(d for d in range(today + 2, today + 500) if jm.is_shire_day(d))
opens, ends = ss.sitting_window(q_day)
sp._clear_shire(conn, county)
c1 = sp._shire_case(conn, "sct_theft", "theft", ACC1, county,
                    accuser=ACCUSER, minted=(q_day - 4) * 1440)
c2 = sp._shire_case(conn, "sct_trespass", "trespass", ACC2, county,
                    accuser=ACCUSER, minted=(q_day - 3) * 1440)
from db import deeds  # noqa: E402
deeds.learn(conn, WIT, je._deed_id_of(conn, c1), "saw", (q_day - 4) * 1440,
            queue=False)
# crime-flow FR11 N9: the court calls only witnesses ON THE CASE (the press's named
# witnesses or the inquiry's findings), never a raw eyewitness the lord never found -
# so the eyewitness is laid on the case, as the lord's press would name him
_k1 = je.case_of(conn, c1["id"])
_k1["detail_obj"]["witnesses"] = [{"cid": WIT}]
je._save_case_detail(conn, _k1)
set_abs(opens + 5)
OTHER = probe_harness.rows(
    conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
          "AND NOT r.id STARTS WITH 'aaa_probe' RETURN r.id ORDER BY r.id")[0][0]

fake = FakeClient()
_saved = {"ai": main.ai_client, "ans": main._llama_answers,
          "reck": main.fire_reckoning, "mem": main.close_scene_memories}
main.ai_client = fake
main._llama_answers = lambda: True
main.fire_reckoning = lambda *a, **k: None
main.close_scene_memories = lambda *a, **k: None

try:
    # ---- from anywhere but the Town Hall: refused
    main.character_locations[pid] = OTHER
    try:
        main.shire_convene(main.MootConvene())
        refused = False
    except HTTPException as exc:
        refused = exc.status_code == 409
    check("the shire is refused from a room that is not the Town Hall",
          refused)
    check("...and the room offers nothing there",
          main._shire_here_payload(OTHER, opens + 5) is None)

    # ---- the cast stands in the hall, the lord with them
    main.character_locations[pid] = ROOM
    for cid in (sheriff, ACC1, ACC2, ACCUSER, WIT, D1, D2, D3):
        main.character_locations[cid] = ROOM
    off = main._shire_here_payload(ROOM, opens + 5)
    check("the room offers the shire: here, open, two to be heard",
          off and off["here"] and off["open"] and not off["live"]
          and off["heard"] == 2 and off["chair_name"], str(off))
    cv = main.shire_convene(main.MootConvene())
    check("the shire convenes (the cast stands in the hall)",
          cv.get("convened") is True and cv.get("kind") == "shire",
          str(cv)[:300])
    check("the register is a COURT with NO judge, the sheriff in the chair",
          ps.formal_is_court() and ps.formal_judge() is None
          and ps.formal_chair() == sheriff
          and ss.is_shire_ev(ps.formal_state().get("ev_id")))
    st = main._moot_state()
    check("the state is the shire's: the lord is a doomsman, the first matter "
          "called, no vote chips until it is heard",
          st.get("kind") == "shire" and st.get("court_role") == "doomsman"
          and (st.get("case") or {}).get("crime") == "theft"
          and st.get("chips") == [] and st.get("awaiting_doom") is False,
          str(st)[:300])
    check("the room's offer now reads 'live'",
          (main._shire_here_payload(ROOM, opens + 6) or {}).get("live"))
    try:
        main.shire_convene(main.MootConvene())
        again = False
    except HTTPException as exc:
        again = exc.status_code == 409
    check("a second convene is refused while it sits", again)

    # ---- a vote before the matter is heard is refused
    try:
        main.shire_doom(main.ShireDoom(verb="vote_none"))
        early = False
    except HTTPException as exc:
        early = exc.status_code == 409
    check("a doom before the matter has been heard is refused", early)

    # ---- the hearing: chair, accuser, accused, witness
    roles, last = [], {}
    for _ in range(4):
        pr = main.moot_proceed()
        roles.append(pr.get("role"))
        last[pr.get("role")] = fake.calls[-1] if fake.calls else {}
    check("proceed: chair -> accuser -> accused -> witness (the moot's own "
          "queue)", roles == ["chair", "accuser", "accused", "witness"],
          str(roles))
    acc_head = mpr.COURT_ROLE["accused"].split("{")[0]
    check("...each in the model's own words, the role directive on the "
          "VOLATILE side (never the cached system prompt)",
          pr.get("spoke") is True
          and acc_head in (last.get("accused") or {}).get("user", "")
          and acc_head not in (last.get("accused") or {}).get("sys", ""),
          (last.get("accused") or {}).get("user", "")[-300:])
    pr = main.moot_proceed()
    check("the queue spent, the court awaits the doomsmen",
          pr.get("awaiting_doom") is True, str(pr)[:200])
    st = main._moot_state()
    verbs = [c["verb"] for c in st.get("chips") or []]
    check("the lord, a doomsman, is offered his VOICE: clear, the menu the "
          "law allows a noble for a theft, or let the house decide",
          verbs == ["vote_clear", "vote_fine", "vote_gaol", "vote_banish",
                    "vote_none"], str(verbs))

    # ---- the vote
    try:
        main.shire_doom(main.ShireDoom(verb="vote_hang"))
        bad = False
    except HTTPException as exc:
        bad = exc.status_code == 409
    check("a doom the law does not allow on a theft is not a voice", bad)
    n_calls = len(fake.calls)
    with sp.Pin(0.0):
        d1 = main.shire_doom(main.ShireDoom(verb="vote_none"))
    k1 = je.case_of(conn, c1["id"])
    check("the doomsmen vote and the sheriff pronounces: cleared, 'acquitted' "
          "by the shire", d1.get("ok") is True and d1.get("verdict") == "clear"
          and k1["state"] == "settled"
          and k1["detail_obj"]["doom"]["by"] == "shire", str(d1)[:300])
    check("...in fixed narration (the division, the pronouncement) - nobody "
          "speaks it", len(d1.get("narrations") or []) == 2
          and "doomsmen divide" in d1["narrations"][0]
          and "cleared" in d1["narrations"][1], str(d1.get("narrations")))
    check("...the accused answers the clearing in the model's words, given "
          "the doom as a decided outcome",
          d1.get("spoke") is True and len(fake.calls) == n_calls + 1
          and "SECTION 1.5" in fake.calls[-1]["user"]
          and mpr.doom_directive("acquit") in fake.calls[-1]["user"],
          str(d1)[:200])
    check("the next matter is called (the trespass), the shire not yet risen",
          (d1.get("next_case") or {}).get("crime") == "trespass"
          and d1.get("risen") is False and ps.formal_is_court())

    # ---- the second matter: the lord is the ACCUSER here, so he only listens
    conn.execute("MATCH (k:CaseNode {id: $id}) SET k.accuser_id = $p",
                 {"id": c2["id"], "p": pid})
    for _ in range(5):
        main.moot_proceed()
    st = main._moot_state()
    check("as the accuser the lord is offered only 'hear the doomsmen'",
          st.get("court_role") == "accuser"
          and [c["verb"] for c in st.get("chips") or []] == ["vote_none"],
          str(st)[:300])
    try:
        main.shire_doom(main.ShireDoom(verb="vote_fine"))
        forbidden = False
    except HTTPException as exc:
        forbidden = exc.status_code == 403
    check("...and he casts no voice (403)", forbidden)
    with sp.Pin(0.99999):
        d2 = main.shire_doom(main.ShireDoom(verb="vote_none"))
    k2 = je.case_of(conn, c2["id"])
    check("the house finds against: a doom by the shire, the accused answers",
          d2.get("ok") is True and d2.get("verdict") == "guilty"
          and k2["state"] == "settled"
          and k2["detail_obj"]["doom"]["by"] == "shire", str(d2)[:300])
    check("the docket spent, the sheriff RISES the court",
          d2.get("risen") is True and not ps.formal_live()
          and any("rises the shire" in n for n in d2.get("narrations") or []),
          str(d2)[:300])
    sit = ss.sitting_of(conn, ss.event_id(county, q_day))
    check("the sitting is resolved and cannot be convened again",
          sit and sit["state"] == "resolved"
          and not ss.convene_check(conn, ROOM, opens + 20)["ok"])
    check("the room offers nothing once it has risen",
          main._shire_here_payload(ROOM, opens + 21) is None)
finally:
    main.ai_client = _saved["ai"]
    main._llama_answers = _saved["ans"]
    main.fire_reckoning = _saved["reck"]
    main.close_scene_memories = _saved["mem"]
    ps.set_formal(False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
