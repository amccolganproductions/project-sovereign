"""
intrigue_book_probe.py - the Intrigue Book's HTTP doors, the Rulers/dossier cross-links and the daily hook
(Epic C phase C5, Part D).

Runs offline on a COPY of the world (imports main, no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe intrigue_book_probe

  A  the routes     start (running), refusals with a reason, invite by letter (roof refused), an inbound invitation
                    (nowhere while sealed, in `invitations` once read, `backing` once answered), a plot against the
                    lord (hidden until learned), a third-party plot (hidden until learned), withdraw, strike refused
                    unripe, abandon (-> ended), leverage and spies leaves
  B  the Rulers sheet   UNKNOWN keeps exactly the public keys (no known_plots); KNOWN lists only the plots he knows
  C  the dossier        `intrigue` ABSENT until a plot of his touches the soul
  D  the daily hook     tick_engine calls plot_schemes.daily_pass; 7 one-day passes == one 7-day jump
"""
import copy
import datetime
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import player_api  # noqa: E402
import rulers_api  # noqa: E402
import intrigue_api as api  # noqa: E402
from db import deeds, drama_engine, plots, post_engine  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import plot_schemes as ps  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import realm_knowledge as rk  # noqa: E402

PASS = 0
FAIL = 0
conn = main.conn

UNKNOWN_KEYS = {"id", "name", "label", "rank", "tier", "knowledge", "held", "serves", "resolved", "holder", "vacant",
                "county", "hierarchy", "wars", "family", "religion", "diplomacy",
                "war_intent", "your_spies"}   # C6 (carriers): what HIS people report rides even an unknown sheet


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _place(cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def _set_edge(a, b, rel, score):
    conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{rel}]->(b:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) CREATE (a)-[:{rel} {{score: $s}}]->(b)",
                 {"a": a, "b": b, "s": int(score)})


def _ids(items, key="id"):
    return [x.get(key) for x in items]


def book():
    return api.api_intrigue_book()


def buckets():
    return book()["buckets"]


def run():
    api.configure(conn)
    rulers_api.configure(conn)
    player_api.configure(conn)
    plots.ensure_schema(conn)
    deeds.ensure_schema(conn)
    ps.ensure_schema(conn)
    ph.wire(conn)
    P, _ = ph.world_ids(conn)
    forts = [str(r[0]) for r in ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                                              "RETURN f.id ORDER BY f.id ASC LIMIT 3")]
    check("fixture: two forts", len(forts) >= 2, str(forts))
    if len(forts) < 2:
        return
    A, B = forts[0], forts[1]
    g_date, _ = drama_engine.game_clock(conn)
    yr = int((g_date or datetime.date(1066, 9, 15)).year)
    adult = datetime.date(yr - 30, 3, 3)
    t0 = drama_engine.now_abs(conn) or 561_000_000

    names = {"tgt": ("probe Itgt", "Lord"), "ins": ("probe Iins", "Cook"), "roof": ("probe Iroof", "Servant"),
             "npcl": ("probe Inpcl", "Courtier"), "npct": ("probe Inpct", "Courtier"),
             "foe": ("probe Ifoe", "Courtier"), "third": ("probe Ithird", "Courtier"), "hush": ("probe Ihush", "Courtier"),
             "hushv": ("probe Ihushv", "Courtier"), "lk": ("probe Ilk", "Courtier"), "lh": ("probe Ilh", "Courtier"), "quiet": ("probe Iquiet", "Servant")}
    ids = {k: f"ch_ib_{k}" for k in names}
    pg.insert_placeholder_chars(conn, [{"char_id": ids[k], "name": n, "dob": adult, "gender": "Male", "roles": [r]}
                                       for k, (n, r) in names.items()])
    home_B = ("tgt", "ins", "npcl", "npct", "third", "hush", "hushv", "lk", "lh")
    for k in ids:
        _place(ids[k], B if k in home_B else A)
    _place(P, A)
    for k in ids:
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)", {"a": P, "b": ids[k]})
    for r in ph.rows(conn, "MATCH (p:PlotNode) WHERE p.leader_id = $p AND p.state IN ['brewing','ripe'] RETURN p.id", {"p": P}):
        plots.set_state(conn, str(r[0]), "abandoned", now_min=t0)

    # ---------------------------------------------------------------- A  the routes
    print("A. the routes")
    b0 = book()
    check("the book opens with every bucket and the spies leaf",
          b0["ok"] and {"running", "backing", "against_you", "known_elsewhere", "invitations", "ended", "leverage"} <= set(b0["buckets"])
          and "spies" in b0 and "secrets_held" in b0["buckets"]["leverage"])
    check("nothing runs yet", not b0["buckets"]["running"])
    tv = api.api_intrigue_target(ids["tgt"])
    check("the target view lists options by chip", tv["ok"] and tv["can_start"] and len(tv["options"]) == 9 and tv["busy_plot_id"] is None, str(tv)[:200])
    bad = api.api_intrigue_start(api.StartPlotBody(target_id=ids["tgt"], kind="kill", aim="nonsense"))
    check("a bad start is a refusal with a reason, not a 500", bad.get("ok") is False and bad.get("reason"), str(bad))
    s1 = api.api_intrigue_start(api.StartPlotBody(target_id=ids["tgt"], kind="kill", aim="poison"))
    pid = s1.get("plot_id", "")
    check("start: the plot is minted", s1.get("ok") and pid, str(s1))
    run_b = buckets()["running"]
    check("it lists in `running` with the lord as leader, word-only odds, no digits",
          len(run_b) == 1 and run_b[0]["id"] == pid and any(m["role"] == "leader" for m in run_b[0]["members"])
          and not re.search(r"\d", str(run_b[0]["odds_band"]) + str(run_b[0]["secrecy_band"]) + str(run_b[0]["ripeness"]["band"])),
          str(run_b)[:300])
    again = api.api_intrigue_start(api.StartPlotBody(target_id=ids["npct"], kind="undermine", aim="slander"))
    check("a second led plot is refused with its reason", again.get("ok") is False and again.get("reason"), str(again))
    tv2 = api.api_intrigue_target(ids["ins"])
    check("the target view now offers recruiting for the running plot", tv2["ok"] and tv2["busy_plot_id"] == pid
          and tv2["recruiting_for"] and tv2["recruiting_for"]["plot_id"] == pid, str(tv2)[:300])
    roof = api.api_intrigue_invite_letter(api.InviteLetterBody(plot_id=pid, target_id=ids["roof"], role="supporter", body="Come."))
    check("a letter to a soul under his own roof is refused with the reason", roof.get("ok") is False and roof.get("reason") == ps.ROOF_REFUSAL, str(roof))
    inv = api.api_intrigue_invite_letter(api.InviteLetterBody(plot_id=pid, target_id=ids["ins"], role="recruit", job="food", body="A matter for you."))
    check("a letter to a far soul rides", inv.get("ok") and inv.get("letter_id"), str(inv))
    pend = buckets()["running"][0]["pending_invites"]
    check("it shows as a pending invitation on his plot", any(x["cid"] == ids["ins"] for x in pend), str(pend))
    ns = api.api_intrigue_strike(api.PlotIdBody(plot_id=pid))
    check("strike refused while unripe, in plain words", ns.get("ok") is False and ns.get("reason"), str(ns))

    # an inbound invitation: nowhere while sealed, in the book once read, backing once answered
    npl = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ids["npcl"], target_id=ids["npct"], court_id=B,
                            started_min=t0, ripe_min=t0 + 99999, detail={"c2_plot": True, "refused": [], "leaks": 0},
                            record_deed=True)
    _set_edge(ids["npcl"], P, "OPINION_OF", 30)
    iv = ps.issue_npc_invitation(conn, npl, P, "supporter", now_min=t0 + 100)
    check("fixture: an NPC invites the lord by letter", iv.get("ok") and iv.get("letter_id"), str(iv))
    bk = buckets()
    check("before the seal is broken: no invitation, no known plot", not bk["invitations"] and npl not in str(bk["known_elsewhere"]))
    lt = post_engine.load_letter(conn, iv["letter_id"])
    ps.on_letter_delivered(conn, lt, P, t0 + 200)
    check("delivered but unread: still nowhere", not buckets()["invitations"])
    ps.on_letter_read(conn, lt, P, t0 + 300)
    bk = buckets()
    check("the seal broken: the invitation is in the book with its chips",
          len(bk["invitations"]) == 1 and bk["invitations"][0]["plot_id"] == npl
          and bk["invitations"][0]["matter_id"] == f"plot_invite:{npl}", str(bk["invitations"]))
    ans = api.api_intrigue_answer(api.AnswerInviteBody(plot_id=npl, choice="back"))
    bk = buckets()
    check("answer 'back': the invitation clears and the pledge rides (backing, reply_riding)",
          ans.get("ok") and not bk["invitations"]
          and any(x["id"] == npl and x["membership_state"] == "reply_riding" for x in bk["backing"]), str(ans) + str(bk["backing"])[:200])
    wd = api.api_intrigue_withdraw(api.PlotIdBody(plot_id=npl))
    check("withdraw answers (ok or a reason, never a crash)", isinstance(wd, dict) and (wd.get("ok") or wd.get("reason")), str(wd))
    nf = api.api_intrigue_answer(api.AnswerInviteBody(plot_id="plt_nonexistent", choice="back"))
    check("answering a plot that is not there is a refusal", nf.get("ok") is False and nf.get("reason"), str(nf))

    # a plot against the lord, and a third-party plot: hidden until he learns them
    hid = plots.create_plot(conn, kind="undermine", aim="dues", leader_id=ids["foe"], target_id=P, court_id=A, started_min=t0,
                            ripe_min=t0 + 99999, detail={"c2_plot": True}, record_deed=True)
    third = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ids["third"], target_id=ids["npct"], court_id=B,
                              started_min=t0, ripe_min=t0 + 99999, detail={"c2_plot": True}, record_deed=True)
    secret = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ids["hush"], target_id=ids["hushv"], court_id=B,
                               started_min=t0, ripe_min=t0 + 99999, detail={"c2_plot": True}, record_deed=True)
    bk = buckets()
    flat = str(bk)
    check("fog: a plot against him, a third-party plot and a secret one he has not learned appear nowhere",
          hid and third and secret and hid not in flat and third not in flat and secret not in flat)
    deeds.learn(conn, P, f"deed_plot_begun_{hid}", "told", t0 + 400, feel=False, queue=False)
    deeds.learn(conn, P, f"deed_plot_begun_{third}", "told", t0 + 400, feel=False, queue=False)
    bk = buckets()
    check("learned: the plot against him is in `against_you` with a known member",
          any(x["id"] == hid and x["known_members"] for x in bk["against_you"]), str(bk["against_you"])[:300])
    check("learned: the third-party plot is in `known_elsewhere`", any(x["id"] == third for x in bk["known_elsewhere"]))
    check("the plot he never learned is STILL nowhere", secret not in str(bk))

    # abandon -> ended
    ab = api.api_intrigue_abandon(api.PlotIdBody(plot_id=pid))
    bk = buckets()
    check("abandon: off `running`, into `ended`", ab.get("ok") and not bk["running"] and any(x["id"] == pid for x in bk["ended"]), str(ab))
    check("spies leaf is present (a seat holder or none)", "spymaster" in book()["spies"])

    # ---------------------------------------------------------------- B  the Rulers sheet
    print("B. the Rulers sheet")
    pid_ = rk.player_id(conn)
    today = rk.today_ord(conn)
    conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
    rk.invalidate()
    sv = rk.survey(conn, pid_, today)
    unknown = [t for t in sorted(sv.tier_name) if sv.tier(t) == rk.UNKNOWN and sv.holder.get(t) and sv.holder[t] != pid_
               and sv.top_title(sv.holder[t]) == t and t in sv.liege]
    check("fixture: a realm he does not know", bool(unknown))
    if unknown:
        tA = unknown[0]
        R = sv.holder[tA]
        _place(R, B)
        court_r = ps.court_of_soul(conn, R)
        known_p = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ids["lk"], target_id=R, court_id=court_r or B,
                                    started_min=t0, ripe_min=t0 + 99999, detail={"c2_plot": True}, record_deed=True)
        hid_p = plots.create_plot(conn, kind="undermine", aim="dues", leader_id=ids["lh"], target_id=R, court_id=court_r or B,
                                  started_min=t0, ripe_min=t0 + 99999, detail={"c2_plot": True}, record_deed=True)
        deeds.learn(conn, P, f"deed_plot_begun_{known_p}", "told", t0 + 500, feel=False, queue=False)
        rk.invalidate()
        s = rulers_api.ruler_sheet(tA)
        check("UNKNOWN: exactly the public keys, no known_plots", set(s) == UNKNOWN_KEYS and "known_plots" not in s, str(set(s) ^ UNKNOWN_KEYS))
        rk.record_known(conn, pid_, tA, today + 30)
        rk.invalidate()
        s = rulers_api.ruler_sheet(tA)
        check("KNOWN: the sheet carries known_plots", s["knowledge"]["tier"] == "known" and isinstance(s.get("known_plots"), list), str(s.get("known_plots")))
        kp = s.get("known_plots") or []
        if court_r:
            check("KNOWN: lists the plot he learned of at that court, never the one he did not",
                  any(x.get("id") == known_p for x in kp) and not any(x.get("id") == hid_p for x in kp), f"known_p={known_p} hid_p={hid_p} got={[x.get(chr(105)+chr(100)) for x in kp]}")
        else:
            check("KNOWN: (holder has no court) never lists a plot he has not learned", not any(x.get("id") == hid_p for x in kp))
        check("KNOWN: no digits in a plot's words", not re.search(r"\d", str([{k: v for k, v in x.items()
                                                                                    if k not in ("id", "deed_ids", "known_members", "target", "court")}
                                                                                   for x in kp])))

    # ---------------------------------------------------------------- C  the dossier
    print("C. the dossier")
    page = player_api._character_dossier_impl(ids["quiet"])
    check("no plot touches the soul: `intrigue` ABSENT (never null or {})", isinstance(page, dict) and "intrigue" not in page and len(page) > 5, str(list(page)[:6]))
    s3 = api.api_intrigue_start(api.StartPlotBody(target_id=ids["quiet"], kind="undermine", aim="slander"))
    check("fixture: a new plot against the quiet soul", s3.get("ok"), str(s3))
    page = player_api._character_dossier_impl(ids["quiet"])
    check("his own plot targets him: the badge is attached", isinstance(page.get("intrigue"), dict)
          and page["intrigue"].get("targeted_by_my_plot") == s3.get("plot_id"), str(page.get("intrigue")))
    page = player_api._character_dossier_impl(ids["tgt"])
    check("a soul no live plot of his touches stays clean", "intrigue" not in page, str(page.get("intrigue")))
    api.api_intrigue_abandon(api.PlotIdBody(plot_id=s3.get("plot_id", "")))

    # ---------------------------------------------------------------- D  the daily hook
    print("D. the daily hook")
    import inspect
    import tick_engine
    src = inspect.getsource(tick_engine)
    i_leaks, i_ps, i_justice = src.find("plot_leaks.daily_pass"), src.find("plot_schemes.daily_pass"), src.find("justice_engine.daily_pass")
    check("tick_engine runs plot_schemes.daily_pass once a day, after plot leaks and before justice and the word pass",
          0 < i_leaks < i_ps < i_justice, f"{i_leaks} {i_ps} {i_justice}")
    cols = {r[0] for r in ph.rows(conn, "CALL table_info('GameState') RETURN name")}
    check("GameState.plot_schemes_day exists", "plot_schemes_day" in cols)
    from db import schema as _schema
    check("old worlds get it from the migrations", any("plot_schemes_day" in m for m in _schema.GAMESTATE_MIGRATIONS)
          if hasattr(_schema, "GAMESTATE_MIGRATIONS") else "plot_schemes_day" in open(_schema.__file__, encoding="utf-8").read())

    def invites_of(plot_ids):
        out = {}
        for p in plot_ids:
            det = (plots.get_plot(conn, p) or {}).get("detail_obj") or {}
            out[p] = {c: e.get("state") for c, e in sorted((det.get("invites") or {}).items())}
        return out

    live = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=ids["third"], target_id=ids["npct"], court_id=B,
                             started_min=t0, ripe_min=t0 + 999999, detail={"c2_plot": True}, record_deed=True)
    d0 = (t0 // 1440) + 100

    def seed():
        det = plots.get_plot(conn, live)["detail_obj"]
        det["invites"] = {f"ch_ib_old{i}": {"role": "supporter", "job": "", "via": "letter", "state": "awaiting",
                                           "invited_min": (d0 - 20 + i * 3) * 1440} for i in range(6)}
        det["invites"]["ch_ib_ride"] = {"role": "supporter", "job": "", "via": "letter", "state": "riding",
                                        "invited_min": (d0 - 40) * 1440}
        plots.save_detail(conn, live, det)
        ps.seed_state(conn, d0)

    seed()
    for d in range(d0 + 1, d0 + 8):
        ps.daily_pass(conn, d)
    single = invites_of([live])
    seed()
    ps.daily_pass(conn, d0 + 7)
    jump = invites_of([live])
    check("7 one-day passes == one 7-day jump", single == jump, f"{single} vs {jump}")
    check("the passes did lapse the stale ones (not vacuous)", sum(1 for v in single[live].values() if v == "lapsed") >= 2, str(single))
    row = ph.rows(conn, "MATCH (g:GameState) RETURN g.plot_schemes_day")
    check("the cursor sits on the last day, a re-tick of it does nothing", int(row[0][0]) == d0 + 7 and ps.daily_pass(conn, d0 + 7)["days"] == 0)


def main_():
    print("=== intrigue book probe ===")
    run()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main_()
