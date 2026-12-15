"""Offline probe for Epic C Phase C5 Part A: plot_schemes.py (the player's plots, invitations, replies, withdrawal, strike).
Fixtures of its own on a pristine world copy. SOVEREIGN_NO_LLM=1."""
from __future__ import annotations

import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


def _set_edge(conn, a, b, rel, score):
    conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{rel}]->(b:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) CREATE (a)-[:{rel} {{score: $s}}]->(b)",
                 {"a": a, "b": b, "s": int(score)})


def _knows(conn, cid, did) -> bool:
    from db import probe_harness as ph
    return bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"c": cid, "d": did}))


def _in_plot(conn, cid, pid) -> bool:
    from db import probe_harness as ph
    return bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[:IN_PLOT]->(p:PlotNode {id: $p}) RETURN p.id", {"c": cid, "p": pid}))


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def run_probe() -> None:
    from db import deeds, drama_engine, plots, plot_keep, plot_leaks, plot_recruit, post_engine, court_plot_outcomes
    from db import court_plots, household_roles, officer_missions
    from db import placeholder_generator as pg
    from db import plot_schemes as ps
    from db import probe_harness as ph

    work = tempfile.mkdtemp(prefix="plot_schemes_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "plot_schemes_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        ps.ensure_schema(conn)
        ph.assert_single_identity()

        prow = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
        P = str(prow[0][0]) if prow else "ch_ps_player"
        forts = [str(r[0]) for r in ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id ASC LIMIT 3")]
        if len(forts) < 2:
            check("world has two forts", False, str(forts))
            return
        A, B = forts[0], forts[1]
        g_date, _ = drama_engine.game_clock(conn)
        yr = int((g_date or datetime.date(1066, 9, 15)).year)
        adult, kid = datetime.date(yr - 30, 3, 3), datetime.date(yr - 6, 3, 3)
        t0 = drama_engine.now_abs(conn) or 561_000_000

        names = {
            "tgt": ("probe Tgtb", "Lord"), "tga": ("probe Tgta", "Lord"), "ins": ("probe Insider", "Cook"),
            "fv": ("probe Farvia", "Servant"), "fl": ("probe Farlost", "Servant"), "fi": ("probe Farint", "Servant"),
            "fw": ("probe Farwith", "Servant"), "roof": ("probe Roof", "Servant"), "sup": ("probe Supa", "Servant"),
            "dec": ("probe Dec", "Servant"), "rep": ("probe Rep", "Servant"), "ear": ("probe Ear", "Servant"),
            "npcl": ("probe Npcldr", "Courtier"), "npct": ("probe Npctgt", "Courtier"), "npcv": ("probe Npcv", "Courtier"),
            "lord": ("probe Borderlord", "Lord"), "spy": ("probe Spy", "Courtier"), "kid": ("probe Kid", "Page"),
        }
        ids = {k: f"ch_ps_{k}" for k in names}
        cast = [{"char_id": ids[k], "name": n, "dob": (kid if k == "kid" else adult), "gender": "Male", "roles": [r]}
                for k, (n, r) in names.items()]
        pg.insert_placeholder_chars(conn, cast)
        home_B = ("tgt", "ins", "fv", "fl", "fi", "fw", "npcl", "npct", "lord", "spy")
        for k in ids:
            _place(conn, ids[k], B if k in home_B else A)
        _place(conn, P, A)
        for k in ids:
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)",
                         {"a": P, "b": ids[k]})
        for r in ph.rows(conn, "MATCH (p:PlotNode) WHERE p.leader_id = $p AND p.state IN ['brewing','ripe'] RETURN p.id", {"p": P}):
            plots.set_state(conn, str(r[0]), "abandoned", now_min=t0)

        # ---------------------------------------------------------------- 1. start / one-led-plot / abandon
        check("fixtures: player and target in different keeps", ps.court_of_soul(conn, P) == A and ps.court_of_soul(conn, ids["tgt"]) == B)
        opts = ps.plot_options_for_target(conn, P, ids["tgt"])
        # six kill/undermine options + C8's three depose aims (closed to a plain lord with no claim on the target)
        check("nine options listed, poison/blade/slander ok for a plain target, depose closed without a claim",
              len(opts) == 9 and all(o["ok"] for o in opts if o["aim"] in ("poison", "blade", "slander"))
              and not any(o["ok"] for o in opts if o["kind"] == "depose"), str(opts)[:300])
        check("a child cannot be the quarry", not ps.can_start_plot(conn, P, ids["kid"], "kill", "blade")["ok"])
        s1 = ps.start_plot(conn, P, ids["tgt"], "kill", "poison", now_min=t0)
        pid = s1.get("plot_id", "")
        plot = plots.get_plot(conn, pid) or {}
        det = plot.get("detail_obj") or {}
        check("start_plot mints a plot marked c5 and c2 (one engine), leader edge, secret begun deed",
              s1["ok"] and det.get("c5_plot") and det.get("c2_plot") and _in_plot(conn, P, pid) and _knows(conn, P, f"deed_plot_begun_{pid}"), str(s1))
        check("far quarry ripens in three weeks, not days", int(plot.get("ripe_min", 0)) == t0 + 21 * 1440)
        check("second led plot refused", not ps.start_plot(conn, P, ids["tga"], "undermine", "slander", now_min=t0 + 1)["ok"])
        check("abandon frees the slot", ps.abandon_plot(conn, P, pid, now_min=t0 + 2)["ok"] and
              plots.get_plot(conn, pid)["state"] == "abandoned")
        s1b = ps.start_plot(conn, P, ids["tgt"], "kill", "poison", now_min=t0)
        check("same-minute restart gets a NEW live plot", s1b["ok"] and s1b["plot_id"] != pid and
              plots.get_plot(conn, s1b["plot_id"])["state"] == "brewing")
        pid = s1b["plot_id"]
        begun = f"deed_plot_begun_{pid}"

        # ---------------------------------------------------------------- 2. face to face (C2's door)
        eligible = ps.eligible_asks_for_soul(conn, P, ids["sup"])
        check("eligible ask carries jobs for the aim", eligible is not None and eligible["plot_id"] == pid and
              any(j["key"] == "food" for j in eligible["jobs"]))
        check("target and child are not asked", ps.eligible_asks_for_soul(conn, P, ids["tgt"]) is None and
              ps.eligible_asks_for_soul(conn, P, ids["kid"]) is None)
        check("validate_parley_ask rejects a bad job", not ps.validate_parley_ask(conn, P, ids["sup"], pid, "recruit", "nonsense")["ok"])
        _set_edge(conn, ids["ins"], P, "OPINION_OF", 80)
        r_acc = ps.apply_parley_verdict(conn, pid, P, ids["ins"], "recruit", "accept", job="food", now_min=t0 + 10, place_id=A,
                                         earshot_cids=(ids["ear"],))
        check("accept as recruit: IN_PLOT, conspired deed, invite ledger 'parley'",
              r_acc["ok"] and _in_plot(conn, ids["ins"], pid) and deeds.get(conn, f"deed_conspired_{pid}_{ids['ins']}") is not None and
              plots.get_plot(conn, pid)["detail_obj"]["invites"][ids["ins"]]["via"] == "parley")
        check("earshot bystander learns the plot", _knows(conn, ids["ear"], begun))
        n_before = len(ph.rows(conn, "MATCH (d:Deed) WHERE d.kind IN ['conspired','pledged'] AND d.ref_id = $p RETURN d.id", {"p": pid}))
        r_dec = ps.apply_parley_verdict(conn, pid, P, ids["dec"], "supporter", "decline", now_min=t0 + 11, place_id=A)
        n_after = len(ph.rows(conn, "MATCH (d:Deed) WHERE d.kind IN ['conspired','pledged'] AND d.ref_id = $p RETURN d.id", {"p": pid}))
        check("decline mints no conspiracy deed and no edge", r_dec["ok"] and n_before == n_after and not _in_plot(conn, ids["dec"], pid) and
              plots.get_plot(conn, pid)["detail_obj"]["invites"][ids["dec"]]["state"] == "refused")
        check("a refuser is not asked again", ps.eligible_asks_for_soul(conn, P, ids["dec"]) is None)
        r_rep = ps.apply_parley_verdict(conn, pid, P, ids["rep"], "recruit", "report", now_min=t0 + 12, place_id=A)
        check("report goes through C2's informer door (informed deed, not joined)",
              r_rep["ok"] and not _in_plot(conn, ids["rep"], pid) and
              bool(ph.rows(conn, "MATCH (d:Deed) WHERE d.kind = 'informed' AND d.ref_id = $p RETURN d.id", {"p": pid})))
        str0 = plots.get_plot(conn, pid)["strength"]
        sec0 = plots.get_plot(conn, pid)["secrecy"]
        ps.apply_parley_verdict(conn, pid, P, ids["sup"], "supporter", "accept", now_min=t0 + 13, place_id=A)
        pl = plots.get_plot(conn, pid)
        check("supporter accept: pledged, strength up, secrecy down",
              _in_plot(conn, ids["sup"], pid) and deeds.get(conn, f"deed_pledged_{pid}_{ids['sup']}") is not None and
              pl["strength"] >= str0 and pl["secrecy"] < sec0)

        # ---------------------------------------------------------------- 3. letters: roof, riding, lost, intercepted, clean
        rf = ps.send_letter_invite(conn, P, ids["roof"], pid, "supporter", body="Meet me.", now_min=t0 + 20)
        check("a soul under his own roof is refused a letter (face to face only)", not rf["ok"] and rf["reason"] == ps.ROOF_REFUSAL)
        check("an empty player letter is refused", not ps.send_letter_invite(conn, P, ids["fv"], pid, "recruit", job="food", body="  ")["ok"])
        real_decide = ps.decide_invite_offscreen
        ps.decide_invite_offscreen = lambda *a, **k: "accept"
        real_h = ps._h01
        try:
            lets = {}
            for key in ("fv", "fl", "fi", "fw"):
                res = ps.send_letter_invite(conn, P, ids[key], pid, "recruit", job="hand", body="A matter for you.", now_min=t0 + 30)
                lets[key] = res.get("letter_id", "")
                check(f"letter invite {key} rides", res["ok"] and bool(lets[key]))
            e_fv = plots.get_plot(conn, pid)["detail_obj"]["invites"][ids["fv"]]
            check("outbound invite is 'riding' and its letter carries the plot keys",
                  e_fv["state"] == "riding" and post_engine.load_letter(conn, lets["fv"]).get("plot_invite_ids") == [pid])

            # deliver to the NPCs: they read, decide (accept), and seal replies
            replies = {}
            for key in ("fv", "fl", "fi", "fw"):
                lt = post_engine.load_letter(conn, lets[key])
                ps.on_letter_delivered(conn, lt, ids[key], t0 + 3000)
                ent = plots.get_plot(conn, pid)["detail_obj"]["invites"][ids[key]]
                replies[key] = ent.get("reply_letter_id", "")
                check(f"{key}: reply sealed and riding", ent["state"] == "reply_riding" and bool(replies[key]), str(ent))
            did_fv = f"deed_conspired_{pid}_{ids['fv']}"
            check("reply mints the responder's deed, known to HIM alone; no IN_PLOT, leader ignorant",
                  deeds.get(conn, did_fv) is not None and _knows(conn, ids["fv"], did_fv) and not _knows(conn, P, did_fv)
                  and not _in_plot(conn, ids["fv"], pid))
            rl = post_engine.load_letter(conn, replies["fv"])
            check("reply letter carries deed + plot_reply addressed to the leader",
                  rl["recipient_cid"] == P and rl["deed_ids"] == [did_fv] and rl["plot_reply"]["choice"] == "join")

            # LOST reply
            ps._h01 = lambda k: 0.0 if "plot_mail_loss" in k else 0.99
            hz = ps.check_plot_mail_road_hazard(conn, post_engine.load_letter(conn, replies["fl"]), A, t0 + 4000, 3)
            check("lost reply: hazard says lost, never IN_PLOT, leader never learns",
                  hz == "lost" and post_engine.load_letter(conn, replies["fl"])["state"] == "lost" and
                  not _in_plot(conn, ids["fl"], pid) and not _knows(conn, P, f"deed_conspired_{pid}_{ids['fl']}") and
                  plots.get_plot(conn, pid)["detail_obj"]["invites"][ids["fl"]]["state"] == "lost")
            check("ordinary mail is untouched by the hazard", ps.check_plot_mail_road_hazard(conn, {"id": "x", "sender_cid": "a", "recipient_cid": "b"}, A, 0, 0) == "")

            # INTERCEPTED reply: patch the lord/spymaster the destination has
            real_lord, real_seat, real_home = household_roles.lord_of_keep, officer_missions.seat_holder, officer_missions.at_home_watching
            household_roles.lord_of_keep = lambda c, f: ids["lord"]
            officer_missions.seat_holder = lambda c, r, role: ids["spy"] if role == "spymaster" else real_seat(c, r, role)
            officer_missions.at_home_watching = lambda *a, **k: True
            ps._h01 = lambda k: 0.99 if "plot_mail_loss" in k else 0.0
            try:
                hz2 = ps.check_plot_mail_road_hazard(conn, post_engine.load_letter(conn, replies["fi"]), B, t0 + 4100, 4)
            finally:
                household_roles.lord_of_keep, officer_missions.seat_holder, officer_missions.at_home_watching = real_lord, real_seat, real_home
            did_fi = f"deed_conspired_{pid}_{ids['fi']}"
            check("intercepted reply: purloined, no IN_PLOT, leader still ignorant, the reader learns the deed",
                  hz2 == "purloined" and post_engine.load_letter(conn, replies["fi"])["state"] == "purloined" and
                  not _in_plot(conn, ids["fi"], pid) and not _knows(conn, P, did_fi) and
                  _knows(conn, ids["spy"], did_fi) and _knows(conn, ids["lord"], did_fi))
            ps._h01 = real_h

            # INTERCEPTED where the PLAYER is the lord of the destination (review blocker 2): the spymaster's find reaches
            # him as WORD (kind spymaster_find) - never taught at the instant of interception, never an item on him
            lid_pl = ps._mint_letter(conn, ids["fi"], ids["npcl"], "", origin="instrument",
                                     extra={"deed_ids": [did_fi], "plot_reply": {"plot_id": pid, "responder_id": ids["fi"], "choice": "join",
                                                                                 "role": "recruit", "job": "hand", "deed_id": did_fi}})
            real_lord2, real_seat2, real_home2 = household_roles.lord_of_keep, officer_missions.seat_holder, officer_missions.at_home_watching
            household_roles.lord_of_keep = lambda c, f: P
            officer_missions.seat_holder = lambda c, r, role: ids["spy"] if role == "spymaster" else real_seat2(c, r, role)
            officer_missions.at_home_watching = lambda *a, **k: True
            ps._h01 = lambda k: 0.99 if "plot_mail_loss" in k else 0.0
            n_find0 = len(ph.rows(conn, "MATCH (e:EventNode) WHERE e.template_key = 'word_spymaster_find' RETURN e.id"))
            try:
                hz3 = ps.check_plot_mail_road_hazard(conn, post_engine.load_letter(conn, lid_pl), B, t0 + 4150, 4)
            finally:
                household_roles.lord_of_keep, officer_missions.seat_holder, officer_missions.at_home_watching = real_lord2, real_seat2, real_home2
                ps._h01 = real_h
            n_find1 = len(ph.rows(conn, "MATCH (e:EventNode) WHERE e.template_key = 'word_spymaster_find' RETURN e.id"))
            check("intercepted for the PLAYER lord: purloined, he is taught nothing at that instant, no item teleported to him",
                  hz3 == "purloined" and not _knows(conn, P, did_fi) and _knows(conn, ids["spy"], did_fi) and
                  not ph.rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id", {"c": P, "i": lid_pl}))
            check("...the spymaster's find rides the carrier door (a word_spymaster_find event), and he is no informer",
                  n_find1 == n_find0 + 1 and not ph.rows(conn, "MATCH (d:Deed) WHERE d.id STARTS WITH $p RETURN d.id", {"p": f"deed_informed_{pid}_{ids['spy']}"}))

            # WITHDRAW while a reply still rides: the earlier courier adds nobody
            wd0 = ps.withdraw_from_plot(conn, ids["fw"], pid, now_min=t0 + 4200)
            check("withdrawing a riding acceptance sends a real letter (nothing crosses the realm instantly)",
                  wd0["ok"] and wd0.get("channel") == "letter" and bool(wd0.get("letter_id")) and
                  plots.get_plot(conn, pid)["detail_obj"]["invites"][ids["fw"]]["state"] == "reply_riding", str(wd0))
            check("a second click while the withdrawal rides is refused (no letter spam)",
                  not ps.withdraw_from_plot(conn, ids["fw"], pid, now_min=t0 + 4210)["ok"])
            ps.on_letter_read(conn, post_engine.load_letter(conn, wd0["letter_id"]), P, t0 + 4900)     # the faster courier
            ps.on_letter_read(conn, post_engine.load_letter(conn, replies["fw"]), P, t0 + 5000)
            check("withdrawn before the acceptance arrives: nobody is added", not _in_plot(conn, ids["fw"], pid))

            # CLEAN arrival, leader (player) reads
            ps.on_letter_delivered(conn, post_engine.load_letter(conn, replies["fv"]), P, t0 + 5000)
            check("delivery to the player does not settle an unread seal", not _in_plot(conn, ids["fv"], pid))
            ps.on_letter_read(conn, post_engine.load_letter(conn, replies["fv"]), P, t0 + 5100)
            check("leader READS the reply: IN_PLOT, leader learns the deed, invite accepted",
                  _in_plot(conn, ids["fv"], pid) and _knows(conn, P, did_fv) and
                  plots.get_plot(conn, pid)["detail_obj"]["invites"][ids["fv"]]["state"] == "accepted")

            # WITHDRAW from afar: the edge leaves only when the letter is read
            wd = ps.withdraw_from_plot(conn, ids["fv"], pid, now_min=t0 + 6000)
            check("remote withdrawal rides; IN_PLOT stays until read", wd["ok"] and wd.get("channel") == "letter" and _in_plot(conn, ids["fv"], pid))
            ps.on_letter_read(conn, post_engine.load_letter(conn, wd["letter_id"]), P, t0 + 7000)
            check("withdrawal read: edge gone, his deed STAYS on record",
                  not _in_plot(conn, ids["fv"], pid) and deeds.get(conn, did_fv) is not None and _knows(conn, ids["fv"], did_fv))
        finally:
            ps.decide_invite_offscreen = real_decide
            ps._h01 = real_h

        # ---------------------------------------------------------------- 4. an NPC plot invites the player (parity), fog
        npl = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ids["npcl"], target_id=ids["npct"], court_id=B,
                                started_min=t0, ripe_min=t0 + 99999, detail={"c2_plot": True, "refused": [], "leaks": 0}, record_deed=True)
        _set_edge(conn, ids["npcl"], P, "OPINION_OF", 30)
        inv = ps.issue_npc_invitation(conn, npl, P, "supporter", now_min=t0 + 8000)
        check("NPC invites the player by letter (other keep)", inv["ok"] and inv.get("letter_id"), str(inv))
        bk = ps.book_payload(conn, P)["buckets"]
        check("an unread inbound invitation is nowhere in the book", not bk["invitations"] and not bk["known_elsewhere"])
        lt = post_engine.load_letter(conn, inv["letter_id"])
        check("no chip cards while the seal is unbroken", ps.letter_invite_cards(conn, lt, P) == [])
        ps.on_letter_delivered(conn, lt, P, t0 + 8100)
        check("delivery alone leaves it riding", plots.get_plot(conn, npl)["detail_obj"]["invites"][P]["state"] == "riding")
        ps.on_letter_read(conn, lt, P, t0 + 8200)
        bk = ps.book_payload(conn, P)["buckets"]
        cards = ps.letter_invite_cards(conn, lt, P)
        check("breaking the seal: awaiting, in the book, chips offered, the inviter not branded an informer",
              len(bk["invitations"]) == 1 and cards and {c["id"] for c in cards[0]["choices"]} >= {"back", "refuse", "report"} and
              not ph.rows(conn, "MATCH (d:Deed) WHERE d.kind = 'informed' AND d.ref_id = $p RETURN d.id", {"p": npl}))
        ans = ps.answer_invitation(conn, npl, P, "back", channel="letter", now_min=t0 + 8300)
        did_pl = f"deed_pledged_{npl}_{P}"
        check("player's remote 'back' mints his pledge for HIM alone; leader not told, no edge",
              ans["ok"] and ans["state"] == "reply_riding" and _knows(conn, P, did_pl) and not _knows(conn, ids["npcl"], did_pl)
              and not _in_plot(conn, P, npl))
        ps.on_letter_delivered(conn, post_engine.load_letter(conn, ans["letter_id"]), ids["npcl"], t0 + 9000)
        check("NPC leader receives it: IN_PLOT supporter, leader learns the pledge", _in_plot(conn, P, npl) and _knows(conn, ids["npcl"], did_pl))

        # an uncovered plot against the player is nowhere in his book
        hid = plots.create_plot(conn, kind="undermine", aim="dues", leader_id=ids["npcv"], target_id=P, court_id=A, started_min=t0,
                                ripe_min=t0 + 99999, detail={"c2_plot": True}, record_deed=True)
        bk = ps.book_payload(conn, P)["buckets"]
        check("fog: uncovered plot against the player is in no bucket", hid and all(hid not in str(bk[k]) for k in bk))
        deeds.learn(conn, P, f"deed_plot_begun_{hid}", "told", t0 + 9500, feel=False, queue=False)
        bk = ps.book_payload(conn, P)["buckets"]
        check("once he learns it, it appears in against_you with the leader named",
              any(x["id"] == hid and x["known_members"] for x in bk["against_you"]), str(bk["against_you"]))

        # NPC to NPC parity: a different keep -> a real letter to the other NPC, who answers by rule and rides back
        plots.set_state(conn, npl, "abandoned", now_min=t0 + 9600)
        npl2 = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ids["npcl"], target_id=ids["npct"], court_id=B,
                                 started_min=t0 + 9700, ripe_min=t0 + 99999, detail={"c2_plot": True, "refused": [], "leaks": 0}, record_deed=True)
        inv2 = ps.issue_npc_invitation(conn, npl2, ids["npcv"], "supporter", now_min=t0 + 9800)
        check("NPC invites an NPC through the same function", inv2["ok"] and inv2.get("letter_id"))
        ps.on_letter_delivered(conn, post_engine.load_letter(conn, inv2["letter_id"]), ids["npcv"], t0 + 9900)
        ent2 = plots.get_plot(conn, npl2)["detail_obj"]["invites"][ids["npcv"]]
        check("the invited NPC decided by rule and a real return letter rides to the leader (or he refused/reported)",
              ent2["state"] in ("reply_riding", "reported") and (ent2["state"] != "reply_riding" or
                                                                 post_engine.load_letter(conn, ent2["reply_letter_id"])["recipient_cid"] == ids["npcl"]), str(ent2))

        # ---------------------------------------------------------------- 5. one engine per plot; the player's plot leaks daily
        plots.set_state(conn, npl2, "abandoned", now_min=t0 + 9950)
        plot = plots.get_plot(conn, pid)
        check("never driven by C4 or the legacy facade", not court_plots.is_c4_plot(plot) and drama_engine._is_modern_plot(plot))
        snap = (plot["strength"], plot["secrecy"], plot["state"], plot["last_step_min"])
        ps.seed_state(conn, 100)
        ps.daily_pass(conn, 107)
        pl2 = plots.get_plot(conn, pid)
        check("plot_schemes.daily_pass steps no plot", (pl2["strength"], pl2["secrecy"], pl2["state"], pl2["last_step_min"]) == snap)
        day = t0 // 1440 + 25
        # Pin c2_leak| rolls so the 25-day catchup triggers one deterministic leak on `day`
        # (proving leaking + ripening) without world traits/spymaster exposing the plot first.
        real_dh = drama_engine.h01
        drama_engine.h01 = lambda k: (
            0.0 if k == f"c2_leak|{pid}|{ids['ins']}|{day}"
            else 0.99 if str(k).startswith("c2_leak|")
            else real_dh(k)
        )
        try:
            plot_leaks.daily_pass(conn, day)
        finally:
            drama_engine.h01 = real_dh
        pl_after = plots.get_plot(conn, pid)
        check("plot_leaks (C2's one engine) leaks and ripens the player's plot",
              pl_after["detail_obj"].get("last_leak_day") == day
              and pl_after["state"] == "ripe"
              and int(pl_after["detail_obj"].get("leaks") or 0) >= 1)

        # ---------------------------------------------------------------- 6. invitation lapses + cursor
        det = plots.get_plot(conn, pid)["detail_obj"]
        det["invites"]["ch_ps_stale"] = {"role": "supporter", "job": "", "via": "letter", "state": "awaiting",
                                         "invited_min": (day - 40) * 1440}
        plots.save_detail(conn, pid, det)
        ps.seed_state(conn, day - 1)
        ps.daily_pass(conn, day)
        check("daily_pass lapses a stale awaiting invitation", plots.get_plot(conn, pid)["detail_obj"]["invites"]["ch_ps_stale"]["state"] == "lapsed")
        row = ph.rows(conn, "MATCH (g:GameState) RETURN g.plot_schemes_day")
        check("daily_pass stamps its cursor and is idempotent", int(row[0][0]) == day and ps.daily_pass(conn, day)["days"] == 0)

        # ---------------------------------------------------------------- 7. REMOTE strike through the letter-recruited insider
        plots.set_state(conn, pid, "ripe", now_min=day * 1440)
        real_h01 = court_plot_outcomes.h01
        court_plot_outcomes.h01 = lambda k: 0.10 if "cplot_strike" in k else 0.99
        try:
            g = ps.can_strike(conn, P, pid, now_min=day * 1440, locations=None)
            check("can_strike: far away but a sworn hand inside their walls", g["ok"] and g["mode"] == "remote" and g["hand_cid"] == ids["ins"], str(g))
            res = ps.execute_strike(conn, P, pid, now_min=day * 1440 + 600)
        finally:
            court_plot_outcomes.h01 = real_h01
        after = plots.get_plot(conn, pid)
        check("remote poison strike through the insider: poisoned, plot succeeded, c2 mark restored",
              res["ok"] and res["mode"] == "remote" and after["detail_obj"]["strike"]["outcome"] == "poisoned" and
              after["state"] == "succeeded" and
              after["detail_obj"].get("c2_plot") and after["detail_obj"]["strike"]["hand_cid"] == ids["ins"], str(res))
        check("speed of word: the response carries no outcome while the hand's account is on the road; the book still shows it loosed",
              not res.get("word") or ("outcome" not in res and "state" not in res and ps.outcome_awaits_word(conn, after)))
        if res.get("word"):
            bkw = ps.book_payload(conn, P)["buckets"]
            check("...and the book holds the plot as struck-awaiting-word, not ended",
                  any(r["id"] == pid and r["state"] == "struck" and not r["can_abandon"] for r in bkw["running"]) and
                  not any(r["id"] == pid for r in bkw["ended"]))
        check("the outcome rides back as word, the leader is taught nothing at once", not _knows(conn, P, f"deed_poison_{pid}"))
        # ---------------------------------------------------------------- 7b. SKIM and COUNCIL (review blockers 0 and 4)
        from db import lieges, purse
        rulerB = str(household_roles.lord_of_keep(conn, B) or "")
        topB = str(lieges.top_title(conn, rulerB) or "") if rulerB else ""
        if rulerB and topB and rulerB != P:
            skp = plots.create_plot(conn, kind="undermine", aim="skim", leader_id=P, target_id=rulerB, court_id=B,
                                    started_min=day * 1440, ripe_min=day * 1440, leader_job="hand",
                                    detail={"c5_plot": True, "c2_plot": True, "invites": {}, "refused": [], "leaks": 0}, record_deed=True)
            plots.add_member(conn, skp, ids["ins"], "recruit", job="hand", since_min=day * 1440, record_deed=True)
            plots.set_state(conn, skp, "ripe", now_min=day * 1440)
            ctx_sk = ps._court_ctx(conn, plots.get_plot(conn, skp), day)
            check("skim: the court context names the target's top title (its real chest)", ctx_sk["ruler_top_tid"] == topB, str(ctx_sk))
            g_sk = ps.can_strike(conn, P, skp, now_min=day * 1440 + 100)
            check("skim from afar goes through the sworn hand (court_plot_outcomes), not plot_strike", g_sk["ok"] and g_sk["mode"] == "remote", str(g_sk))
            moved = []
            real_bal, real_tr, real_h2 = purse.balance, purse.transfer, court_plot_outcomes.h01
            purse.balance = lambda c, ep, *a, **k: 500 if ep == ("title", topB) else real_bal(c, ep, *a, **k)
            purse.transfer = lambda c, src, dst, n, *a, **k: (moved.append((src, dst, n)) or n)
            court_plot_outcomes.h01 = lambda k: 0.99 if "cplot_skim_audit" in k else 0.0
            try:
                ex_sk = ps.execute_strike(conn, P, skp, now_min=day * 1440 + 200)
            finally:
                purse.balance, purse.transfer, court_plot_outcomes.h01 = real_bal, real_tr, real_h2
            check("skim strikes for real: coin moves from the target's title chest to the leader, never 'chest_empty'",
                  ex_sk["ok"] and moved and moved[0][0] == ("title", topB) and moved[0][1] == ("char", P) and
                  plots.get_plot(conn, skp)["detail_obj"]["strike"]["outcome"] == "skimmed", str(ex_sk))
            cnp = plots.create_plot(conn, kind="undermine", aim="council", leader_id=P, target_id=rulerB, court_id=B,
                                    started_min=day * 1440, ripe_min=day * 1440, leader_job="hand",
                                    detail={"c5_plot": True, "c2_plot": True, "invites": {}, "refused": [], "leaks": 0}, record_deed=True)
            plots.add_member(conn, cnp, ids["ins"], "recruit", job="voice", since_min=day * 1440, record_deed=True)
            plots.set_state(conn, cnp, "ripe", now_min=day * 1440)
            g_cn = ps.can_strike(conn, P, cnp, now_min=day * 1440 + 300)
            check("council against a landed ruler (no seat of his own) is refused from afar, not silently abandoned",
                  not g_cn["ok"] and "within their walls" in g_cn["reason"], str(g_cn))
            plots.set_state(conn, cnp, "abandoned", now_min=day * 1440 + 400)
        else:
            check("skim fixture: a titled lord keeps the target's keep", False, f"{rulerB!r} {topB!r}")
        s2 = ps.start_plot(conn, P, ids["tga"], "undermine", "slander", now_min=day * 1440 + 700)
        # a plot at the keep we are standing in ripens in days, and strikes through plot_strike
        check("a quarry in the lord's own keep ripens in four days", s2["ok"] and
              plots.get_plot(conn, s2["plot_id"])["ripe_min"] == day * 1440 + 700 + 4 * 1440)
        p2 = s2["plot_id"]
        gs = ps.can_strike(conn, P, p2, now_min=day * 1440 + 800)
        check("not ripe yet: refused in plain words", not gs["ok"] and "ripe" in gs["reason"])
        plots.set_state(conn, p2, "ripe", now_min=day * 1440 + 900)
        gs = ps.can_strike(conn, P, p2, now_min=day * 1440 + 6000)
        check("in the keep the C2 striker answers (mode keep)", gs.get("mode") == "keep", str(gs))
        ex = ps.execute_strike(conn, P, p2, now_min=day * 1440 + 6000)
        check("execute_strike in a keep is plot_strike's verdict, not a second rule", ex.get("mode") == "keep" and ex.get("plot_id") == p2, str(ex))
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass
        try:
            if db is not None:
                db.close()
        except Exception:
            pass
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    run_probe()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)
    sys.exit(0)


