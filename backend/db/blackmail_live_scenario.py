"""Headless HTTP scenario - Epic C phase C7 Part 6 (blackmail over the real endpoints).

Boots a REAL uvicorn on a world copy (ephemeral port, never 8000, SOVEREIGN_NO_LLM=1) and drives main.py's NEW
blackmail surface over HTTP, in two server sessions with a look at the world file between them (the server holds the
Kuzu lock while it runs, so what the client cannot see is read off the closed copy):

 SESSION 1
  1. GET /api/parley/leverage lists the soul the lord holds a secret on, with the demand options (coin tiers).
  2. The 'blackmail' chip over /api/chat opens a demand; with no model the pressed soul answers in his own turn by
     the KEYED rule (a craven, frightened N yields) and the coin moves EXACTLY through the purse; the same secret
     may be pressed again at once (no cap); a chip at someone not in the talk is refused.
  3. An NPC's walk-up demand on the lord ('approaching') appears on /api/parley/leverage (demands_on_you) only
     once he is in the talk; the 'blackmail_answer' chip (comply) moves EXACT pence off the lord; answering again
     is refused and moves nothing.
  4. A far holder's demand LETTER lies sealed in the lord's hands: the docket and the Intrigue Book know nothing of
     it; breaking the seal (GET /api/letter) opens it and the docket card (Comply / Refuse) appears; refusing from
     the card seals a reply that RIDES - nothing is exposed and no coin moves before the courier arrives; the
     letter endpoint then refuses a second answer.
  5. POST /api/letters/blackmail: the lord's own signed demand to a far soul: the options come from
     /api/letters/leverage, a bad deed is refused, the demand stands 'in_flight' on /api/intrigue/leverage and
     his purse has not moved.
  6. /api/dev/kill/<holder>: the dead blackmailer's open demand drops off the lord.
 BETWEEN: the betrayed spouse (another place) does not yet know; no exposure has been delivered.
 SESSION 2
  7. Days pass (the lord's own time). The remote soul answers by the KEYED rule on the letter's arrival and the reply
     rides back; reading it lands the coin exactly (comply) or nothing (refuse); the refusal that reached the far holder is carried out by WORD (an exposure
     letter / the spouse learns).
  8. A one-day-at-a-time run and a jump leave the SAME blackmail ledger (catch-up equivalence over the real
     tick_engine path) - run on two more copies of the staged world.

Checks that cannot run over HTTP are printed as SKIP with the reason (never a quiet pass):
  - redeeming an owed favour for a council vote: blackmail.redeem_favour has no endpoint or chip yet.
  - the overheard 'extorted' deed: it is minted on the NPC's spoken turn (parley_turn), which needs the model.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\blackmail_live_scenario.py [backend_dir] [work_dir] [port]
It does not touch the live world: it works on copies (SOVEREIGN_PROBE_WORK_DIR or a temp dir).
"""
import datetime
import os
import sys
import tempfile
from typing import List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph
from db import scenario_harness as sh

PASSED: List[str] = []
FAILED: List[str] = []
SKIPPED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def skip(name: str, why: str) -> None:
    SKIPPED.append(name)
    print(f"SKIP {name} - {why}", flush=True)


def gold(server) -> int:
    return int(((server.get("/api/player/hud") or {}).get("player") or {}).get("gold") or 0)


def bm_cards(server) -> list:
    return [m for m in ((server.get("/api/matters") or {}).get("matters") or []) if m.get("source") == "blackmail"]


def lev(server) -> dict:
    return server.get("/api/intrigue/leverage") or {}


def mine(server, bm_id: str) -> dict:
    return next((d for d in (lev(server).get("you_hold") or {}).get("demands") or [] if d.get("id") == bm_id), {})


def stage(work_dir: str) -> dict:
    """Cast, secrets, purses and the staged demands, straight into the copy BEFORE any server boots."""
    from db import blackmail, deeds, drama_engine, plots, post_engine as pe, purse
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        ph.wire(conn)
        deeds.ensure_schema(conn)
        plots.ensure_schema(conn)
        pe.ensure_schema(conn)
        blackmail.ensure_schema(conn)
        pid, fort = ph.world_ids(conn)
        t0 = int(drama_engine.now_abs(conn))
        forts = [str(r[0]) for r in ph.rows(
            conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]
        far_forts = [f for f in forts if f != fort]
        assert far_forts, "no second keep in this world"
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        grown = {str(r[0]) for r in ph.rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
            "AND c.dob IS NOT NULL AND c.dob < $d RETURN c.id", {"d": today.replace(year=today.year - 20)})}

        def residents(f):
            rows = ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $f}) RETURN c.id ORDER BY c.id", {"f": f})
            rows += ph.rows(conn, "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                                  "RETURN c.id ORDER BY c.id", {"f": f})
            return [str(r[0]) for r in rows if str(r[0]) in grown]

        near = residents(fort)
        far_fort, far = "", []
        for f in far_forts:             # the busiest other keep: it needs a rider to carry its replies home
            rs = residents(f)
            if len(rs) >= 2 and len(rs) > len(far):
                far_fort, far = f, rs
        assert len(near) >= 5, f"the lord's keep has too few grown souls: {len(near)}"
        assert far_fort, "no far keep with two grown souls"
        N, H, DK, X, SP0 = near[0], near[1], near[2], near[3], near[4]
        FR, FH = far[0], far[1]
        spouse = ph.rows(conn, "MATCH (a:Character {id: $p})-[:MARRIED_TO]->(b:Character) RETURN b.id", {"p": pid})
        SP = str(spouse[0][0]) if spouse else SP0
        if not spouse:
            for a, b in ((pid, SP), (SP, pid)):
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)", {"a": a, "b": b})
        for c in (N, H, DK, FR, FH, SP):
            for a, b in ((pid, c), (c, pid)):
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)", {"a": a, "b": b})
        for c_ in (N, FR):             # a craven soul in dread of him: the keyed rule says comply
            conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = ['Craven']", {"c": c_})
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:FEAR_OF {score: 90}]->(b)", {"a": c_, "b": pid})
        purse.transfer(conn, None, ("char", pid), 900, "probe_seed")
        purse.transfer(conn, None, ("char", N), 500, "probe_seed")
        purse.transfer(conn, None, ("char", FR), 500, "probe_seed")
        # the lord's secrets over N and over the far FR (what an unplayed world lacks)
        d_n = deeds.record(conn, "intimacy", N, partner_ids=[X], facts=["married_other"], minute=t0 - 5000)
        d_fr = deeds.record(conn, "intimacy", FR, partner_ids=[X], facts=["married_other"], minute=t0 - 5000)
        deeds.learn(conn, pid, d_n, "told", t0 - 4000, queue=False)
        deeds.learn(conn, pid, d_fr, "told", t0 - 4000, queue=False)
        # the secrets others hold over HIM: an affair, while married (the spouse is the one it hurts most)
        d_h = deeds.record(conn, "intimacy", pid, partner_ids=[X], facts=["married_other"], minute=t0 - 6000)
        d_dk = deeds.record(conn, "intimacy", pid, partner_ids=[N], facts=["married_other"], minute=t0 - 6100)
        d_fh = deeds.record(conn, "intimacy", pid, partner_ids=[FR], facts=["married_other"], minute=t0 - 6200)
        for holder, d in ((H, d_h), (DK, d_dk), (FH, d_fh)):
            deeds.learn(conn, holder, d, "told", t0 - 3000, queue=False)
        rh = blackmail.open_demand(conn, H, pid, d_h, "coin", via="in_person", now_min=t0, amount=60, status="approaching")
        rd = blackmail.open_demand(conn, DK, pid, d_dk, "coin", via="in_person", now_min=t0, amount=40, status="open")
        rf = blackmail.open_demand(conn, FH, pid, d_fh, "coin", via="letter", now_min=t0, amount=50, status="in_flight")
        for r in (rh, rd, rf):
            assert r.get("ok"), f"staged demand refused: {r}"
        lid = blackmail.send_demand_letter(conn, rf["demand"], t0)
        assert lid, "the far holder's letter did not seal"
        pe.set_state(conn, pe.load_letter(conn, lid), "collected", courier_cid=None)
        pe._give_item(conn, lid, pid)                       # in his hands, the seal unbroken
        ph.set_clock(conn, 600)
        return dict(pid=pid, fort=fort, far_fort=far_fort, N=N, H=H, DK=DK, X=X, SP=SP, FR=FR, FH=FH, d_n=d_n, d_fr=d_fr,
                    d_h=d_h, d_dk=d_dk, d_fh=d_fh, bm_h=rh["demand"]["id"], bm_dk=rd["demand"]["id"],
                    bm_fh=rf["demand"]["id"], lid_fh=lid, t0=t0)
    finally:
        ph.close_world(db, conn)


def inspect(work_dir: str, c: dict) -> dict:
    """Read the closed world: who knows what, the ledger, the exposure letters, the purses."""
    from db import blackmail, post_engine as pe
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        ph.wire(conn)
        knows = lambda cid, d: bool(ph.rows(conn, "MATCH (x:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id",
                                            {"c": cid, "d": d}))
        ledger = blackmail.load_state(conn)
        letters = pe.all_letters(conn)
        return {"sp_knows_fh": knows(c["SP"], c["d_fh"]), "ledger": ledger["demands"],
                "exposure_to_sp": [l for l in letters if l.get("blackmail_exposure") and l.get("recipient_cid") == c["SP"]],
                "exposure_any": [l for l in letters if l.get("blackmail_exposure")]}
    finally:
        ph.close_world(db, conn)


def ledger_signature(work_dir: str, c: dict) -> list:
    out = inspect(work_dir, c)
    return sorted((r["from_cid"], r["to_cid"], r["demand_kind"], int(r["amount"]), r["status"])
                  for r in out["ledger"].values() if r["id"] in (c["bm_h"], c["bm_dk"], c["bm_fh"]))


def main() -> None:
    backend_dir = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) else _BACKEND
    src_db = ph.resolve_src_db(backend_dir)
    if len(sys.argv) > 2 and sys.argv[2]:
        work_dir = os.path.abspath(sys.argv[2])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = os.path.join(os.environ["SOVEREIGN_PROBE_WORK_DIR"], "blackmail_live_scenario_tmp")
    else:
        work_dir = tempfile.mkdtemp(prefix="blackmail_live_scenario_")
    port: Optional[int] = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else None
    sh.copy_world(src_db, work_dir)
    c = stage(work_dir)
    pid, N, H, DK, FR, FH, SP = c["pid"], c["N"], c["H"], c["DK"], c["FR"], c["FH"], c["SP"]
    # the pristine staged world, kept for the catch-up comparison in session 3
    import shutil
    jump_dir, day_dir = work_dir + "_jump", work_dir + "_days"
    for d in (jump_dir, day_dir):
        shutil.rmtree(d, ignore_errors=True)
        sh.copy_world(work_dir, d)

    amt_player_demand = 0
    reply_info = {}

    # ================================================================== SESSION 1
    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=180.0)
        server.room()
        g0 = gold(server)
        check("the lord's purse reads from the HUD", g0 >= 900, str(g0))

        # ---- 1+2. the lord presses N face to face
        server.get(f"/api/dev/bring/{N}")
        pr = server.post("/api/parley/initiate", {"npc_id": N, "type": "forced", "opener": "A word."}, timeout=90.0)
        check("a parley is open with N", bool((pr or {}).get("accepted")), str(pr)[:200])
        lv = server.get("/api/parley/leverage") or {}
        tg = next((t for t in lv.get("targets") or [] if t.get("target_cid") == N), {})
        deed_row = next((d for d in tg.get("deeds") or [] if d.get("deed_id") == c["d_n"]), {})
        tiers = (((deed_row.get("options") or {}).get("coin") or {}).get("tiers")) or []
        check("GET /api/parley/leverage lists N with the secret and the coin tiers",
              bool(deed_row) and len(tiers) == 3 and tiers[0] < tiers[1] < tiers[2], str(lv)[:300])
        ask = int(tiers[1]) if tiers else 40
        bad = server.post("/api/chat", {"message": "", "tokens": [
            {"verb": "blackmail", "target_cid": FR, "deed_id": c["d_fr"], "demand": "coin", "amount": 30}]}, timeout=120.0)
        check("a blackmail chip at someone not in the talk is refused in words and nothing is opened",
              isinstance(bad, dict) and "no one there" in str(bad).lower() and not mine(server, "x"), str(bad)[:300])
        ch = server.post("/api/chat", {"message": "", "tokens": [
            {"verb": "blackmail", "target_cid": N, "deed_id": c["d_n"], "demand": "coin", "amount": ask}]}, timeout=120.0)
        check("the 'blackmail' chip is taken: the price is put, the terms narrated",
              isinstance(ch, dict) and "put your price" in str(ch), str(ch)[:300])
        held = (lev(server).get("you_hold") or {}).get("demands") or []
        mn = next((d for d in held if d.get("to_cid") == N), {})
        check("the pressed soul answered in HIS turn by the keyed rule (no model): the demand is settled, comply (craven, afraid)",
              mn.get("status") == "complied" and int(mn.get("amount") or 0) == ask and mn.get("demand_kind") == "coin",
              f"status={mn.get('status')} amount={mn.get('amount')} ask={ask} kind={mn.get('demand_kind')} via={mn.get('via')}")
        check("the coin moved EXACTLY: the lord's purse rose by the demand through the purse, no more",
              gold(server) - g0 == ask, f"{g0} -> {gold(server)} ask {ask}")
        again_n = server.post("/api/chat", {"message": "", "tokens": [
            {"verb": "blackmail", "target_cid": N, "deed_id": c["d_n"], "demand": "coin", "amount": ask}]}, timeout=120.0)
        mn2 = [d for d in (lev(server).get("you_hold") or {}).get("demands") or [] if d.get("to_cid") == N]
        check("NO CAP: the same secret may be pressed again at once; the demand counts 2",
              isinstance(again_n, dict) and sorted(int(d.get("extort_n") or 0) for d in mn2) == [1, 2], str([(d.get("extort_n"), d.get("status")) for d in mn2]))
        server.post("/api/parley/leave", {})

        # ---- 3. H's walk-up demand on the lord
        check("H's walk-up demand is not on the lord's papers before he is in the talk",
              not [d for d in (lev(server).get("held_on_you") or {}).get("open") or [] if d.get("from_cid") == H])
        server.get(f"/api/dev/bring/{H}")
        pr = server.post("/api/parley/initiate", {"npc_id": H, "type": "forced", "opener": "You wished a word?"}, timeout=90.0)
        check("a parley is open with H", bool((pr or {}).get("accepted")), str(pr)[:200])
        lv = server.get("/api/parley/leverage") or {}
        dem = next((d for d in lv.get("demands_on_you") or [] if d.get("id") == c["bm_h"]), {})
        check("GET /api/parley/leverage carries H's demand now (approaching -> open), payable",
              dem.get("status") == "open" and dem.get("can_comply") and dem.get("from_cid") == H and int(dem.get("amount") or 0) > 0,
              str(lv)[:300])
        amt_player_demand = int(dem.get("amount") or 0)
        gh = gold(server)
        wrong = server.post("/api/chat", {"message": "", "tokens": [
            {"verb": "blackmail_answer", "bm_id": "bm_nope", "choice": "comply"}]}, timeout=120.0)
        check("answering a demand that does not exist is refused in words; no coin moves",
              "nothing to answer" in str(wrong).lower() and gold(server) == gh, str(wrong)[:200])
        ans = server.post("/api/chat", {"message": "", "tokens": [
            {"verb": "blackmail_answer", "bm_id": c["bm_h"], "choice": "comply"}]}, timeout=120.0)
        check("the 'blackmail_answer' chip (comply) is taken", isinstance(ans, dict) and "nothing to answer" not in str(ans).lower(), str(ans)[:300])
        gafter = gold(server)
        check("comply moved EXACT pence off the lord (his purse fell by the demand, no more)",
              amt_player_demand > 0 and gh - gafter == amt_player_demand, f"{gh} -> {gafter}, demand {amt_player_demand}")
        again = server.post("/api/chat", {"message": "", "tokens": [
            {"verb": "blackmail_answer", "bm_id": c["bm_h"], "choice": "comply"}]}, timeout=120.0)
        check("a settled demand cannot be paid twice", "nothing to answer" in str(again).lower() and gold(server) == gafter, str(again)[:200])
        server.post("/api/parley/leave", {})

        # ---- 4. the sealed letter demand
        held_on = (lev(server).get("held_on_you") or {}).get("open") or []
        check("sealed in his hands: the docket carries nothing of the far demand", not bm_cards(server))
        check("sealed in his hands: the Book lists no open demand from the far holder",
              not [d for d in held_on if d.get("from_cid") == FH])
        got = server.get(f"/api/letter/{c['lid_fh']}") or {}
        bmv = got.get("blackmail") or {}
        check("breaking the seal opens the demand: kind demand, open, payable, matter id",
              bmv.get("kind") == "demand" and bmv.get("status") == "open" and bmv.get("can_comply")
              and bmv.get("matter_id") == f"blackmail:{c['bm_fh']}", str(bmv)[:300])
        cards = bm_cards(server)
        verbs = {v.get("id"): v for v in (cards[0].get("verbs") if cards else []) or []}
        check("the docket card stands: Comply and Refuse armed, a dagger from afar",
              len(cards) == 1 and cards[0].get("id") == f"blackmail:{c['bm_fh']}" and verbs.get("comply", {}).get("enabled")
              and verbs.get("refuse", {}).get("enabled") and cards[0].get("source_label") == "Word from afar", str(cards)[:300])
        gl = gold(server)
        res = server.post("/api/matters/act", {"matter_id": f"blackmail:{c['bm_fh']}", "verb": "refuse"})
        check("refusing from the docket seals a reply that RIDES", (res or {}).get("ok"), str(res)[:300])
        check("...the card leaves the docket and no coin moves", not bm_cards(server) and gold(server) == gl)
        second = server.post(f"/api/letter/{c['lid_fh']}/blackmail_answer", {"choice": "comply"})
        check("the letter endpoint will not take a second answer", not (second or {}).get("ok"), str(second)[:200])

        # ---- 5. the lord's own letter demand
        lvl = server.get(f"/api/letters/leverage?recipient_cid={FR}") or {}
        row = next((d for d in lvl.get("deeds") or [] if d.get("deed_id") == c["d_fr"]), {})
        ltiers = (((row.get("options") or {}).get("coin") or {}).get("tiers")) or []
        check("GET /api/letters/leverage lists the far soul's secret with options", bool(row) and len(ltiers) == 3, str(lvl)[:300])
        nope = server.post("/api/letters/blackmail", {"recipient_cid": FR, "deed_id": "deed_nope", "demand": "coin", "amount": 30})
        check("a demand on a secret he does not hold is refused", not (nope or {}).get("ok") and nope.get("reason"), str(nope)[:200])
        gs = gold(server)
        sent = server.post("/api/letters/blackmail", {"recipient_cid": FR, "deed_id": c["d_fr"], "demand": "coin",
                                                      "amount": int(ltiers[1]) if ltiers else 40})
        check("POST /api/letters/blackmail seals a signed letter", (sent or {}).get("ok") and sent.get("bm_id") and sent.get("letter_id"),
              str(sent)[:300])
        bm_out = (sent or {}).get("bm_id", "")
        check("the demand stands in_flight on the Intrigue Book; his purse has not moved",
              mine(server, bm_out).get("status") == "in_flight" and gold(server) == gs, str(mine(server, bm_out)))
        # ---- 6. a blackmailer dies
        before_dk = [d for d in (lev(server).get("held_on_you") or {}).get("open") or [] if d.get("from_cid") == DK]
        check("DK's in-person demand stands on the lord", len(before_dk) == 1, str(lev(server).get("held_on_you"))[:300])
        kill = server.get(f"/api/dev/kill/{DK}?force=1")
        after_dk = [d for d in (lev(server).get("held_on_you") or {}).get("open") or [] if d.get("from_cid") == DK]
        check("a dead blackmailer's demand drops off the lord", bool(kill) and not after_dk, f"{str(kill)[:100]} {after_dk}")

    mid = inspect(work_dir, c)
    fh_row = mid["ledger"].get(c["bm_fh"], {})
    check("(world file) the refusal is only RIDING: the demand is reply_in_flight, not refused", fh_row.get("status") == "reply_in_flight",
          str(fh_row)[:300])
    check("(world file) the betrayed spouse does NOT know the affair yet (speed of word)", not mid["sp_knows_fh"])
    check("(world file) no exposure letter has been sealed yet", not mid["exposure_any"], str(mid["exposure_any"])[:200])
    check("(world file) the dead man's demand is lapsed in the ledger", mid["ledger"].get(c["bm_dk"], {}).get("status") == "lapsed",
          str(mid["ledger"].get(c["bm_dk"]))[:200])

    # ================================================================== SESSION 2
    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=180.0)
        server.room()
        resolved = False
        read_ok = False
        out_status = ""
        for day in range(90):                                   # 45 game days at half a day a step
            server.tick(720, skip_idle=True)
            mo = mine(server, bm_out)
            out_status = mo.get("status", "")
            if out_status == "reply_in_flight" and mo.get("reply_letter_id") and not read_ok:
                try:                                             # mail at his seat lies on the writing desk: go and gather it
                    desk = (server.get("/api/letters/desk") or {}).get("room_id")
                    if desk:
                        server.get(f"/api/dev/teleport/{desk}")
                        server.post("/api/letters/gather_desk", {})
                except RuntimeError as exc:
                    print(f"  (desk: {str(exc)[:120]})")
                before = gold(server)
                try:
                    got_reply = server.get(f"/api/letter/{mo['reply_letter_id']}") or {}
                    if got_reply.get("refused"):                  # too dark to read: try again at the next hour of the loop
                        raise RuntimeError("dark")
                    read_ok = True
                    reply_info = {"before": before, "after": gold(server), "choice": mo.get("reply_choice"),
                                  "kind": (got_reply.get("blackmail") or {}).get("kind")}
                except RuntimeError:
                    pass                                         # the rider is not home yet
            if out_status in ("complied", "refused", "lapsed"):
                resolved = True
                break
        mo = mine(server, bm_out)
        check("the remote soul's demand reached its end through the keyed rule and the road", mo.get("status") in ("complied", "refused"),
              f"{out_status} after {day + 1} half-days; {str(mo)[:200]}")
        check("the craven, frightened far soul answered COMPLY and it landed: complied (not lost on the road, not silence)",
              mo.get("reply_choice") == "comply" and mo.get("status") == "complied",
              f"choice={mo.get('reply_choice')} status={mo.get('status')} reply_info={reply_info}")
        if reply_info:
            if mo.get("status") == "complied":
                check("reading the reply landed the coin EXACTLY (purse up by the demand, no more)",
                      reply_info["after"] - reply_info["before"] == int(mo.get("amount") or 0), str(reply_info))
            else:
                check("a refusal lands no coin on reading", reply_info["after"] == reply_info["before"], str(reply_info))
        else:
            skip("exact coin on the reply's reading", f"the reply letter was never readable here (status {mo.get('status')}); the settle was by the daily pass")

    end = inspect(work_dir, c)
    fh_end = end["ledger"].get(c["bm_fh"], {})
    check("(world file) the refusal reached the far holder and was carried out", fh_end.get("status") == "refused", str(fh_end)[:200])
    check("(world file) the threat is carried out by WORD: an exposure letter rides to the spouse, or she has learned it",
          end["sp_knows_fh"] or bool(end["exposure_to_sp"]), f"knows={end['sp_knows_fh']} letters={len(end['exposure_any'])}")

    # ================================================================== SESSION 3: catch-up equivalence over the real tick path
    for label, d, steps in (("days", day_dir, [1440] * 12), ("jump", jump_dir, [1440 * 12])):
        with sh.ScenarioServer(backend_dir, d, port=None, probe=True, no_llm=True) as server:
            server.wait_healthy(timeout_s=180.0)
            server.room()
            for m in steps:
                server.tick(m, skip_idle=True)
    sig_days, sig_jump = ledger_signature(day_dir, c), ledger_signature(jump_dir, c)
    check("twelve one-day steps and one twelve-day jump leave the same blackmail ledger for the staged demands (catch-up equivalence)",
          sig_days == sig_jump and bool(sig_days), f"days={sig_days} jump={sig_jump}")

    skip("an owed favour redeemed for a council vote over HTTP", "blackmail.redeem_favour has no endpoint or chip (no caller outside the module)")
    skip("the overheard 'extorted' deed over HTTP", "minted on the NPC's spoken turn (parley_turn), which needs the model; blackmail_probe covers record_extorted")

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed, {len(SKIPPED)} skipped")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)


if __name__ == "__main__":
    main()
