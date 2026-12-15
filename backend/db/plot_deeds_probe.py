"""
plot_deeds_probe.py - Epic C, Phase C1 (Part 2): Plot steps as deeds,
virtue judgments, witness reporting at the speed of word, and dossier
'Schemer' reveal.

Pins on a pristine copied world (never the live file):
  1. CATALOGUE & VIRTUES: plot_begun, conspired, pledged, informed in
     deed_catalog.CATALOG / NEW_KINDS / REACTIONS and virtues.DEED_VIRTUES;
     informed uses family='service' (not shameful) and sides=''; pledged
     carries roles=('actor', 'partner', 'victim'); part_of == '' and
     ref_id == plot_id on recorded plot deeds.
  2. RECORDING, SECRECY & PROSE: publicity='secret' hides plot deeds from
     bystanders while teach_doers=True gives doers via='did'; pledged never
     penalizes the plot leader (under 'partner' or 'plotter') or pollutes
     the leader's secrets; informed is excluded from the informer's shameful
     secrets; chronicle, render_secret, render_known (bare 'saw' vs past
     'told', uncorrupted 'a plot against', 'your plot'), and
     deed_witness.describe match Opus text slots.
  3. REACTIONS & ESTEEM: target learns plot_begun -> 'aggrieved', -30/-25;
     target's rival -> beneficiary +0.5, 'approving', +15/+8; Honest/Loyal
     vs Deceitful/Ambitious witnesses move ESTEEM_OF in opposite directions;
     both leader and co-plotter recruit ('victim') learning informed take
     'aggrieved' and -30/-25; warned target learning informed takes
     'approving' and +15/+8 even when the plotter is close kin or spouse
     (with no negative echo leak); court bystanders stay 'neutral' (0 move).
  4. WITNESS & SPEED OF WORD: deed_witness.worth_queuing returns True for a
     keep witness of plot_begun targeting player_id; deed_witness._tell
     queues deed_report WITHOUT pre-minting informed or teleporting KNOWS_DEED
     to the player before word._spoken / word.on_letter_read delivery (and
     never raises IndexError when told == []); plots in the keep or against
     the lord's spouse/kin also report to the lord via word.send_word;
     reporting conspired/pledged reacts once; leader self-informing is blocked.
  5. SCHEMER REVEAL: player_api._deed_known_hidden reveals 'Schemer' iff
     'Schemer' is in held hidden_traits and the lord knows plot_begun or
     conspired as believed/certain (never saw_unknown, never stamped).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe plot_deeds_probe
"""
import datetime
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import player_api  # noqa: E402
from db import deed_catalog  # noqa: E402
from db import deed_record  # noqa: E402
from db import deed_witness  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import plots  # noqa: E402
from db import post_engine  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import virtues as V  # noqa: E402
from db import word  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(
        ("PASS " if cond else "FAIL ")
        + name
        + (f" - {detail}" if detail and not cond else ""),
        flush=True,
    )


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    for f in FAILED:
        print(f"  FAILED: {f}", flush=True)
    sys.exit(1 if FAILED else 0)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


_seq = {"i": 0}


def mk_soul(
    conn,
    tag,
    year,
    *,
    age=30,
    gender="Male",
    room="",
    traits=(),
    values=(),
    hidden=(),
):
    _seq["i"] += 1
    cid = f"pdp_{tag}_{_seq['i']}"
    insert_placeholder_char(
        conn,
        cid,
        f"Test{_seq['i']} {tag}",
        datetime.date(year - age, 4, 12),
        gender,
        roles=["Noble"],
        visible_traits=list(traits),
        hidden_traits=list(hidden),
    )
    if values:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.values = $v",
            {"c": cid, "v": list(values)},
        )
    if room:
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"c": cid, "l": room},
        )
    return cid


def add_edge(conn, table, a, b, score_val=None):
    if score_val is None:
        conn.execute(
            f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
            f"CREATE (x)-[:{table}]->(y)",
            {"a": a, "b": b},
        )
    else:
        conn.execute(
            f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
            f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
            {"a": a, "b": b, "s": int(score_val)},
        )


def marry(conn, a, b):
    for x, y in ((a, b), (b, a)):
        conn.execute(
            "MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
            "CREATE (x)-[:MARRIED_TO {wed: date('1060-01-01')}]->(y)",
            {"a": x, "b": y},
        )


def get_score(conn, table, a, b):
    r = one(
        conn,
        f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
        f"(y:Character {{id: $b}}) RETURN r.score",
        {"a": a, "b": b},
    )
    return int(r[0] or 0) if r else 0


def find_lord_keep(conn, pid):
    fort = word.lord_place(conn, pid) or word.seat_of(conn, pid) or ""
    room = ""
    if fort:
        r = one(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode) "
            "WHERE s.type = 'Structure' AND rm.type = 'Room' "
            "RETURN rm.id ORDER BY rm.id LIMIT 1",
            {"f": fort},
        )
        room = (r[0] if r else "") or ""
    if not (fort and room):
        r = one(
            conn,
            "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode) "
            "WHERE f.type = 'Fortification' AND s.type = 'Structure' "
            "AND rm.type = 'Room' "
            "RETURN f.id, rm.id ORDER BY f.id, rm.id LIMIT 1",
        )
        if r:
            fort, room = r[0], r[1]
            if pid:
                conn.execute(
                    "MATCH (p:Character {id: $p})-[e:LOCATED_IN]->(:LocationNode) "
                    "DELETE e",
                    {"p": pid},
                )
                conn.execute(
                    "MATCH (p:Character {id: $p}), (l:LocationNode {id: $l}) "
                    "CREATE (p)-[:LOCATED_IN]->(l)",
                    {"p": pid, "l": room},
                )
    other_fort, other_room = "", ""
    if fort:
        r2 = one(
            conn,
            "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode) "
            "WHERE f.type = 'Fortification' AND f.id <> $f "
            "AND s.type = 'Structure' AND rm.type = 'Room' "
            "RETURN f.id, rm.id ORDER BY f.id, rm.id LIMIT 1",
            {"f": fort},
        )
        if r2:
            other_fort, other_room = r2[0], r2[1]
    return fort, room, other_fort or fort, other_room or room


def section_1_catalogue():
    print("\n1. Catalogue, reactions & virtue axis")
    kinds = ("plot_begun", "conspired", "pledged", "informed")
    for k in kinds:
        check(
            f"1.{k} in CATALOG, NEW_KINDS, REACTIONS, DEED_VIRTUES",
            k in deed_catalog.CATALOG
            and k in deed_catalog.NEW_KINDS
            and k not in deed_catalog.LEGACY_KINDS
            and k in deed_catalog.REACTIONS
            and k in V.DEED_VIRTUES,
        )
    check(
        "1.plot_begun/conspired/pledged are secret concealment deeds",
        all(
            deed_catalog.CATALOG[k].family == "concealment"
            and deed_catalog.CATALOG[k].shame is True
            and deed_catalog.CATALOG[k].publicity == "secret"
            and deed_catalog.REACTIONS[k]
            == (("victim",), "crime", "wrong", (("victim_rivals", 0.5),))
            for k in ("plot_begun", "conspired", "pledged")
        ),
    )
    check(
        "1.pledged carries ('actor', 'partner', 'victim') roles",
        deed_catalog.CATALOG["pledged"].roles == ("actor", "partner", "victim"),
        str(deed_catalog.CATALOG["pledged"].roles),
    )
    check(
        "1.informed uses family='service' (shame=False) and neutral onlooker sides=''",
        deed_catalog.CATALOG["informed"].family == "service"
        and deed_catalog.CATALOG["informed"].shame is False
        and deed_catalog.CATALOG["informed"].publicity == "private"
        and deed_catalog.CATALOG["informed"].roles
        == ("actor", "victim", "beneficiary")
        and deed_catalog.REACTIONS["informed"] == (("victim",), "crime", "", ()),
        str(deed_catalog.CATALOG["informed"]),
    )
    check(
        "1.DEED_VIRTUES poles match spec",
        V.DEED_VIRTUES["plot_begun"] == (("Ambitious",), ("Honest", "Loyal"))
        and V.DEED_VIRTUES["conspired"] == ((), ("Honest", "Loyal"))
        and V.DEED_VIRTUES["pledged"] == ((), ("Honest", "Loyal"))
        and V.DEED_VIRTUES["informed"] == (("Honest", "Loyal"), ()),
    )
    check(
        "1.GLAD_RULES remains the legacy seven",
        len(deeds.GLAD_RULES) == 7,
        str(len(deeds.GLAD_RULES)),
    )


def section_2_recording_and_prose(conn, year, fort, room, now_min):
    print("\n2. Recording, secrecy, rendering & pledged leader safety")
    leader = mk_soul(conn, "leader", year, room=room)
    recruit = mk_soul(conn, "recruit", year, room=room)
    supporter = mk_soul(conn, "supporter", year, room=room)
    supporter2 = mk_soul(conn, "supporter2", year, room=room)
    target = mk_soul(conn, "target", year, room=room)
    informer = mk_soul(conn, "informer", year, room=room)
    bystander = mk_soul(conn, "bystander", year, room=room)
    observer = mk_soul(conn, "observer", year, room=room)

    plot_id = "plt_pdp_sec2"
    d_begun = deeds.record(
        conn, "plot_begun", leader, victim_id=target,
        place_id=room, fort_id=fort, minute=now_min,
        since_year=year, ref_id=plot_id, deed_id="pdp_d_begun",
    )
    d_consp = deeds.record(
        conn, "conspired", leader, partner_ids=[recruit], victim_id=target,
        place_id=room, fort_id=fort, minute=now_min + 5,
        since_year=year, ref_id=plot_id, deed_id="pdp_d_consp",
    )
    d_pledged = deeds.record(
        conn, "pledged", supporter, partner_ids=[leader], victim_id=target,
        place_id=room, fort_id=fort, minute=now_min + 10,
        since_year=year, ref_id=plot_id, deed_id="pdp_d_pledged",
    )
    d_pledged_pl = deeds.record(
        conn, "pledged", supporter2, victim_id=target,
        roles={leader: "plotter"},
        place_id=room, fort_id=fort, minute=now_min + 12,
        since_year=year, ref_id=plot_id, deed_id="pdp_d_pledged_pl",
        teach_doers=False,
    )
    deeds.learn(conn, supporter2, d_pledged_pl, "did", now_min + 12, queue=False)
    deeds.learn(conn, leader, d_pledged_pl, "told", now_min + 12, queue=False)

    d_inf = deeds.record(
        conn, "informed", informer, victim_id=leader,
        roles={recruit: "victim"}, beneficiary_ids=[target],
        place_id=room, fort_id=fort, minute=now_min + 15,
        since_year=year, ref_id=plot_id, deed_id="pdp_d_inf",
    )

    for tag, did in (("plot_begun", d_begun), ("conspired", d_consp),
                     ("pledged", d_pledged), ("informed", d_inf)):
        row = deeds.get(conn, did)
        check(
            f"2.{tag} recorded with part_of=='' and ref_id==plot_id",
            bool(row)
            and (row.get("part_of") or "") == ""
            and row.get("ref_id") == plot_id,
            str(row),
        )

    check(
        "2.secret publicity keeps bystanders ignorant while doers get via='did'",
        deeds.via_of(conn, bystander, d_begun) == ""
        and deeds.via_of(conn, bystander, d_consp) == ""
        and deeds.via_of(conn, bystander, d_pledged) == ""
        and deeds.via_of(conn, target, d_begun) == ""
        and deeds.via_of(conn, leader, d_begun) == "did"
        and deeds.via_of(conn, leader, d_consp) == "did"
        and deeds.via_of(conn, recruit, d_consp) == "did"
        and deeds.via_of(conn, supporter, d_pledged) == "did"
        and deeds.via_of(conn, informer, d_inf) == "did",
    )

    # Finding 3: pledged leader takes no 'against' stance, loses 0 regard/esteem,
    # and does not list the supporter's pledge as his own secret.
    deeds.learn(conn, leader, d_pledged, "told", now_min + 11, queue=False)
    check(
        "2.pledged leader (as partner or plotter) takes no 'against' stance and 0 penalty",
        deeds.stance_of(conn, leader, d_pledged).get("stance", "") == ""
        and deeds.stance_of(conn, leader, d_pledged_pl).get("stance", "") == ""
        and get_score(conn, "OPINION_OF", leader, supporter) == 0
        and get_score(conn, "TRUST_OF", leader, supporter) == 0
        and get_score(conn, "OPINION_OF", leader, supporter2) == 0
        and get_score(conn, "TRUST_OF", leader, supporter2) == 0
        and not V.esteem_row(conn, leader, supporter)["exists"]
        and not V.esteem_row(conn, leader, supporter2)["exists"],
    )
    leader_secret_ids = {d["id"] for d in deeds.secrets_of(conn, leader)}
    leader_entry_ids = {e.get("deed_id") for e in deeds.entries_of(conn, leader)}
    supporter_secret_ids = {d["id"] for d in deeds.secrets_of(conn, supporter)}
    informer_secret_ids = {d["id"] for d in deeds.secrets_of(conn, informer)}
    informer_entry_ids = {e.get("deed_id") for e in deeds.entries_of(conn, informer)}
    check(
        "2.pledged sits in supporter's secrets only, never leader's; informed is not a shameful secret",
        d_pledged in supporter_secret_ids
        and d_pledged not in leader_secret_ids
        and d_pledged not in leader_entry_ids
        and not deeds.is_shameful(deeds.get(conn, d_inf))
        and d_inf not in informer_secret_ids
        and d_inf not in informer_entry_ids,
    )

    # Opus text slots: Section 2 (render_secret), Section 3 v2 (render_known),
    # Section 4 (deed_witness.describe), Section 1 (deed_record.render).
    t_name = one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": target})[0]
    l_name = one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": leader})[0]
    r_name = one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": recruit})[0]
    s_name = one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": supporter})[0]
    i_name = one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": informer})[0]

    check(
        "2.render_secret matches Opus Section 2 lines verbatim",
        deeds.render_secret(conn, leader, deeds.get(conn, d_begun))
        == f"I am plotting in secret against {t_name}."
        and deeds.render_secret(conn, leader, deeds.get(conn, d_consp))
        == f"I drew {r_name} into my plot against {t_name}."
        and deeds.render_secret(conn, recruit, deeds.get(conn, d_consp))
        == f"I joined {l_name} in a plot against {t_name}."
        and deeds.render_secret(conn, supporter, deeds.get(conn, d_pledged))
        == f"I have pledged my support to a plot against {t_name}."
        and deeds.render_secret(conn, leader, deeds.get(conn, d_pledged)) == ""
        and deeds.render_secret(conn, informer, deeds.get(conn, d_inf))
        == f"I informed on {l_name}'s plot.",
    )

    rk_saw_begun = deeds.render_known(
        conn, observer, deeds.get(conn, d_begun), "saw", now_min,
        when=False, viewer="",
    )
    rk_told_begun = deeds.render_known(
        conn, observer, deeds.get(conn, d_begun), "told", now_min,
        when=False, viewer="",
    )
    rk_told_consp = deeds.render_known(
        conn, observer, deeds.get(conn, d_consp), "told", now_min,
        when=False, viewer="",
    )
    rk_saw_pledged = deeds.render_known(
        conn, observer, deeds.get(conn, d_pledged), "saw", now_min,
        when=False, viewer="",
    )
    rk_told_pledged = deeds.render_known(
        conn, observer, deeds.get(conn, d_pledged), "told", now_min,
        when=False, viewer="",
    )
    rk_inf_leader = deeds.render_known(
        conn, leader, deeds.get(conn, d_inf), "told", now_min,
        when=False, viewer="",
    )
    rk_inf_target = deeds.render_known(
        conn, target, deeds.get(conn, d_inf), "told", now_min,
        when=False, viewer="",
    )
    check(
        "2.render_known bare vs past tense & 'your plot' match Opus Section 3 v2",
        f"You saw {l_name} plot against {t_name}" in rk_saw_begun
        and f"You were told that {l_name} plotted against {t_name}" in rk_told_begun
        and f"You were told that {l_name} and {r_name} plotted together against {t_name}"
        in rk_told_consp
        and f"You saw {s_name} pledge support to a plot against {t_name}"
        in rk_saw_pledged
        and f"You were told that {s_name} pledged support to a plot against {t_name}"
        in rk_told_pledged
        and "a plotted against" not in rk_told_pledged
        and f"You were told that {i_name} informed on your plot to {t_name}"
        in rk_inf_leader
        and f"You were told that {i_name} informed on {l_name}'s plot to you"
        in rk_inf_target,
        f"{rk_saw_begun} | {rk_told_pledged} | {rk_inf_leader} | {rk_inf_target}",
    )

    check(
        "2.deed_witness.plain matches Opus Section 4 clauses",
        deed_witness.plain(conn, deeds.get(conn, d_begun))
        == f"{l_name} plotted in secret against {t_name}"
        and deed_witness.plain(conn, deeds.get(conn, d_consp))
        == f"{l_name} and {r_name} plotted together against {t_name}"
        and deed_witness.plain(conn, deeds.get(conn, d_pledged))
        == f"{s_name} pledged support to a plot against {t_name}"
        and deed_witness.plain(conn, deeds.get(conn, d_inf))
        == f"{i_name} informed on {l_name}'s plot",
    )

    nm_fn = lambda cid: one(  # noqa: E731
        conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid}
    )[0]
    rec_begun = deed_record.render(
        deeds.get(conn, d_begun), deeds.involved(conn, d_begun),
        nm=nm_fn, viewer=leader, secret_ok=True,
    )
    check(
        "2.deed_record.render formats Opus Section 1 chronicle line",
        rec_begun == f"{year} · you plotted in secret against {t_name}",
        rec_begun,
    )


def section_3_reactions_and_esteem(conn, year, fort, room, now_min):
    print("\n3. Witness archetypes, virtue axis & informed kin/co-plotter rules")
    leader = mk_soul(conn, "s3_leader", year, room=room)
    co_plotter = mk_soul(conn, "s3_recruit", year, room=room)
    target = mk_soul(conn, "s3_target", year, room=room)
    rival = mk_soul(conn, "s3_rival", year, room=room)
    honest_w = mk_soul(
        conn, "s3_honest", year, room=room,
        traits=("Honest", "Loyal", "Calm", "Just"),
        values=("Honest", "Loyal"),
    )
    cunning_w = mk_soul(
        conn, "s3_cunning", year, room=room,
        traits=("Deceitful", "Ambitious", "Calm", "Cynical"),
        values=("Deceitful", "Ambitious"),
    )
    informer = mk_soul(conn, "s3_informer", year, room=room)
    court_bystander = mk_soul(conn, "s3_bystander", year, room=room)

    # Rival of target: IS_RIVAL + OPINION_OF <= -40 BEFORE recording plot_begun
    add_edge(conn, "IS_RIVAL", rival, target)
    add_edge(conn, "IS_RIVAL", target, rival)
    add_edge(conn, "OPINION_OF", rival, target, -55)

    d_plot = deeds.record(
        conn, "plot_begun", leader, victim_id=target,
        place_id=room, fort_id=fort, minute=now_min + 30,
        since_year=year, ref_id="plt_pdp_s3", deed_id="pdp_s3_plot",
    )

    # 3a. Target learns plot_begun -> 'aggrieved', -30 OPINION_OF, -25 TRUST_OF
    deeds.learn(conn, target, d_plot, "told", now_min + 31, queue=False)
    check(
        "3a.target learns plot_begun -> 'aggrieved', OPINION_OF -30, TRUST_OF -25",
        deeds.stance_of(conn, target, d_plot).get("stance") == "aggrieved"
        and get_score(conn, "OPINION_OF", target, leader) == -30
        and get_score(conn, "TRUST_OF", target, leader) == -25,
        f"stance={deeds.stance_of(conn, target, d_plot)} "
        f"op={get_score(conn, 'OPINION_OF', target, leader)} "
        f"tr={get_score(conn, 'TRUST_OF', target, leader)}",
    )

    # 3b. Target's rival -> beneficiary stake +0.5, stance 'approving', opinion rises
    inv_plot = deeds.involved(conn, d_plot)
    sk, sw = deeds.stake_of(conn, rival, deeds.get(conn, d_plot), inv_plot)
    deeds.learn(conn, rival, d_plot, "told", now_min + 32, queue=False)
    check(
        "3b.target's rival -> beneficiary (+0.5), stance 'approving', OPINION_OF > 0",
        (rival, "beneficiary") in inv_plot
        and sk == "beneficiary"
        and sw == 0.5
        and deeds.stance_of(conn, rival, d_plot).get("stance") == "approving"
        and get_score(conn, "OPINION_OF", rival, leader) > 0,
        f"stake=({sk},{sw}) stance={deeds.stance_of(conn, rival, d_plot)} "
        f"op={get_score(conn, 'OPINION_OF', rival, leader)}",
    )

    # 3c. Honest/Loyal witness vs Deceitful/Ambitious witness -> ESTEEM_OF opposite signs
    deeds.learn(conn, honest_w, d_plot, "saw", now_min + 33, queue=False)
    deeds.learn(conn, cunning_w, d_plot, "saw", now_min + 33, queue=False)
    es_honest = V.esteem_row(conn, honest_w, leader)["score"]
    es_cunning = V.esteem_row(conn, cunning_w, leader)["score"]
    check(
        "3c.Honest/Loyal vs Deceitful/Ambitious ESTEEM_OF move in opposite directions on plot_begun",
        es_honest < 0 and es_cunning > 0,
        f"honest={es_honest}, cunning={es_cunning}",
    )

    # 3d. informed: leader & co-plotter ('victim') both get -30/-25 & 'aggrieved';
    # court bystander stays 'neutral' with 0 OPINION_OF/TRUST_OF penalty;
    # Honest/Loyal vs Deceitful witnesses move ESTEEM_OF in opposite directions.
    d_inf = deeds.record(
        conn, "informed", informer, victim_id=leader,
        roles={co_plotter: "victim"}, beneficiary_ids=[target],
        place_id=room, fort_id=fort, minute=now_min + 40,
        since_year=year, ref_id="plt_pdp_s3", deed_id="pdp_s3_inf",
    )
    deeds.learn(conn, leader, d_inf, "told", now_min + 41, queue=False)
    deeds.learn(conn, co_plotter, d_inf, "told", now_min + 41, queue=False)
    deeds.learn(conn, court_bystander, d_inf, "told", now_min + 41, queue=False)
    deeds.learn(conn, honest_w, d_inf, "saw", now_min + 41, queue=False)
    deeds.learn(conn, cunning_w, d_inf, "saw", now_min + 41, queue=False)

    check(
        "3d.leader AND co-plotter recruit both take 'aggrieved' and -30/-25 toward informer",
        deeds.stance_of(conn, leader, d_inf).get("stance") == "aggrieved"
        and get_score(conn, "OPINION_OF", leader, informer) == -30
        and get_score(conn, "TRUST_OF", leader, informer) == -25
        and deeds.stance_of(conn, co_plotter, d_inf).get("stance") == "aggrieved"
        and get_score(conn, "OPINION_OF", co_plotter, informer) == -30
        and get_score(conn, "TRUST_OF", co_plotter, informer) == -25,
        f"leader=({get_score(conn, 'OPINION_OF', leader, informer)},"
        f"{get_score(conn, 'TRUST_OF', leader, informer)}) "
        f"co=({get_score(conn, 'OPINION_OF', co_plotter, informer)},"
        f"{get_score(conn, 'TRUST_OF', co_plotter, informer)})",
    )
    check(
        "3e.court bystander learning informed stays 'neutral' with 0 opinion/trust penalty",
        deeds.stance_of(conn, court_bystander, d_inf).get("stance") == "neutral"
        and get_score(conn, "OPINION_OF", court_bystander, informer) == 0
        and get_score(conn, "TRUST_OF", court_bystander, informer) == 0,
    )
    inf_es_honest = V.esteem_row(conn, honest_w, informer)["score"]
    inf_es_cunning = V.esteem_row(conn, cunning_w, informer)["score"]
    check(
        "3f.informed judged on Honest+Loyal: rises for Honest/Loyal, falls for Deceitful",
        inf_es_honest > 0 and inf_es_cunning < 0,
        f"honest={inf_es_honest}, cunning={inf_es_cunning}",
    )

    # 3g. Warned target approves (+15 / +8) EVEN when the plotter is close kin OR spouse,
    # and stays +15 / +8 after the kin/spouse plotter in the same fort learns informed!
    kin_target = mk_soul(conn, "s3_kin_target", year, room=room)
    kin_brother = mk_soul(conn, "s3_kin_plotter", year, room=room)
    kin_parent = mk_soul(conn, "s3_parent", year, age=58, room=room)
    add_edge(conn, "IS_PARENT_OF", kin_parent, kin_target)
    add_edge(conn, "IS_PARENT_OF", kin_parent, kin_brother)
    spouse_plotter = mk_soul(conn, "s3_spouse_plotter", year, gender="Female", room=room)
    marry(conn, kin_target, spouse_plotter)
    loyal_inf = mk_soul(conn, "s3_loyal_inf", year, room=room)

    d_kin_inf = deeds.record(
        conn, "informed", loyal_inf, victim_id=kin_brother,
        roles={spouse_plotter: "victim"}, beneficiary_ids=[kin_target],
        place_id=room, fort_id=fort, minute=now_min + 50,
        since_year=year, ref_id="plt_pdp_s3_kin", deed_id="pdp_s3_kin_inf",
    )
    deeds.learn(conn, kin_target, d_kin_inf, "told", now_min + 51, queue=False)
    deeds.learn(conn, kin_brother, d_kin_inf, "told", now_min + 52, queue=False)
    deeds.learn(conn, spouse_plotter, d_kin_inf, "told", now_min + 52, queue=False)
    check(
        "3g.warned target approves (+15/+8) even when plotters are his brother and wife (no echo leak)",
        deeds.stance_of(conn, kin_target, d_kin_inf).get("stance") == "approving"
        and get_score(conn, "OPINION_OF", kin_target, loyal_inf) == 15
        and get_score(conn, "TRUST_OF", kin_target, loyal_inf) == 8
        and deeds.stance_of(conn, kin_brother, d_kin_inf).get("stance") == "aggrieved"
        and get_score(conn, "OPINION_OF", kin_brother, loyal_inf) == -30,
        f"stance={deeds.stance_of(conn, kin_target, d_kin_inf)} "
        f"op={get_score(conn, 'OPINION_OF', kin_target, loyal_inf)} "
        f"tr={get_score(conn, 'TRUST_OF', kin_target, loyal_inf)}",
    )


def section_4_witness_and_speed_of_word(conn, year, pid, fort, room, now_min):
    print("\n4. Witness queue gate, _tell, Speed-of-Word & family reports")
    plotter = mk_soul(
        conn, "s4_plotter", year, room=room, hidden=("Schemer",)
    )
    witness = mk_soul(conn, "s4_witness", year, room=room)
    plotter2 = mk_soul(
        conn, "s4_plotter2", year, room=room, hidden=("Schemer",)
    )
    witness2 = mk_soul(conn, "s4_witness2", year, room=room)

    # Clear pass_memo so post_engine.place_of_char sees the freshly placed witness
    try:
        from db import pass_memo
        pass_memo.clear()
    except Exception:
        pass

    plot_id_1 = "plt_pdp_s4_1"
    d_plot_1 = deeds.record(
        conn, "plot_begun", plotter, victim_id=pid,
        place_id=room, fort_id=fort, minute=now_min + 60,
        since_year=year, ref_id=plot_id_1, deed_id="pdp_s4_plot1",
    )
    deeds.learn(conn, witness, d_plot_1, "saw", now_min + 61, feel=False, queue=False)

    d_assault = deeds.record(
        conn, "assault", plotter, victim_id=pid,
        place_id=room, fort_id=fort, minute=now_min + 60,
        since_year=year, crime_key="assault", deed_id="pdp_s4_assault",
    )
    deeds.learn(conn, witness, d_assault, "saw", now_min + 61, feel=False, queue=False)

    check(
        "4a.worth_queuing is True for secret plot targeting player in keep (False for open assault)",
        deed_witness.worth_queuing(conn, witness, d_plot_1) is True
        and deed_witness.worth_queuing(conn, witness, d_assault) is False,
        f"here={post_engine.place_of_char(conn, witness)} "
        f"there={word.lord_place(conn, pid)}",
    )

    # 4b. _tell queues deed_report WITHOUT pre-minting informed or teleporting knowledge to pid
    res_tell = deed_witness._tell(
        conn, witness, deeds.get(conn, d_plot_1), [plotter],
        now_min + 62, live={"room": room},
    )
    ev_1 = res_tell.get("lord")
    inf_id_1 = f"deed_informed_{plot_id_1}_{witness}"
    check(
        "4b._tell queues deed_report without pre-minting informed (Speed-of-Word, no IndexError on empty told)",
        bool(ev_1)
        and res_tell.get("told") == []
        and deeds.get(conn, inf_id_1) is None,
        str(res_tell),
    )
    check(
        "4c.Speed-of-Word: player does NOT know plot_begun or informed before bearer delivery",
        deeds.via_of(conn, pid, d_plot_1) == ""
        and deeds.via_of(conn, pid, inf_id_1) == ""
        and player_api._deed_known_hidden(pid, plotter, ["Schemer"]) == [],
        f"plot_via={deeds.via_of(conn, pid, d_plot_1)} "
        f"inf_via={deeds.via_of(conn, pid, inf_id_1)}",
    )

    # Deliver walk-up via word._spoken -> informed is minted now and player learns BOTH!
    word._spoken(conn, witness, {"ev_ids": [ev_1]})
    check(
        "4d.After word._spoken delivery: informed exists and player knows BOTH plot_begun and informed via 'told'",
        deeds.get(conn, inf_id_1) is not None
        and deeds.via_of(conn, pid, d_plot_1) == "told"
        and deeds.via_of(conn, pid, inf_id_1) == "told",
        f"inf={deeds.get(conn, inf_id_1)} "
        f"plot_via={deeds.via_of(conn, pid, d_plot_1)} "
        f"inf_via={deeds.via_of(conn, pid, inf_id_1)}",
    )

    # 4e. Letter delivery path (word.on_letter_read)
    plot_id_2 = "plt_pdp_s4_2"
    d_plot_2 = deeds.record(
        conn, "plot_begun", plotter2, victim_id=pid,
        place_id=room, fort_id=fort, minute=now_min + 70,
        since_year=year, ref_id=plot_id_2, deed_id="pdp_s4_plot2",
    )
    deeds.learn(conn, witness2, d_plot_2, "saw", now_min + 71, feel=False, queue=False)
    res_tell_2 = deed_witness._tell(
        conn, witness2, deeds.get(conn, d_plot_2), [plotter2],
        now_min + 72, live={"room": room},
    )
    ev_2 = res_tell_2.get("lord")
    inf_id_2 = f"deed_informed_{plot_id_2}_{witness2}"
    check(
        "4e.Letter report: neither informed deed nor player knowledge exists before on_letter_read",
        bool(ev_2)
        and deeds.get(conn, inf_id_2) is None
        and deeds.via_of(conn, pid, d_plot_2) == ""
        and deeds.via_of(conn, pid, inf_id_2) == "",
    )
    word.on_letter_read(
        conn,
        {"word_events": [ev_2], "recipient_cid": pid, "sender_cid": witness2},
        pid,
        now_min + 75,
    )
    check(
        "4f.After word.on_letter_read: informed exists and player knows plot_begun and informed via 'letter'",
        deeds.get(conn, inf_id_2) is not None
        and deeds.via_of(conn, pid, d_plot_2) == "letter"
        and deeds.via_of(conn, pid, inf_id_2) == "letter",
        f"plot_via={deeds.via_of(conn, pid, d_plot_2)} "
        f"inf_via={deeds.via_of(conn, pid, inf_id_2)}",
    )

    # 4g. Plot against lord's child/kin in the keep reports to lord (even when child already knew)
    lord_child = mk_soul(conn, "s4_child", year, age=4, room=room)
    add_edge(conn, "IS_PARENT_OF", pid, lord_child)
    plotter3 = mk_soul(conn, "s4_plotter3", year, room=room)
    witness3 = mk_soul(conn, "s4_witness3", year, room=room)
    plot_id_3 = "plt_pdp_s4_3"
    d_plot_3 = deeds.record(
        conn, "plot_begun", plotter3, victim_id=lord_child,
        place_id=room, fort_id=fort, minute=now_min + 80,
        since_year=year, ref_id=plot_id_3, deed_id="pdp_s4_plot3",
    )
    # Pre-teach lord_child so told == [] while lord_ev is not None (regression check for IndexError)
    deeds.learn(conn, lord_child, d_plot_3, "told", now_min + 80, feel=False, queue=False)
    deeds.learn(conn, witness3, d_plot_3, "saw", now_min + 81, feel=False, queue=False)
    res_tell_3 = deed_witness._tell(
        conn, witness3, deeds.get(conn, d_plot_3), [plotter3],
        now_min + 82, live={"room": room},
    )
    ev_3 = res_tell_3.get("lord")
    inf_id_3 = f"deed_informed_{plot_id_3}_{witness3}"
    check(
        "4g.Plot against lord's child in keep queues deed_report without pre-minting informed or teleporting",
        bool(ev_3)
        and res_tell_3.get("told") == []
        and deeds.via_of(conn, pid, d_plot_3) == ""
        and deeds.get(conn, inf_id_3) is None,
        str(res_tell_3),
    )
    word._spoken(conn, witness3, {"ev_ids": [ev_3]})
    check(
        "4h.Lord learns plot against his child and informed deed exists upon bearer delivery",
        deeds.get(conn, inf_id_3) is not None
        and deeds.via_of(conn, pid, d_plot_3) == "told"
        and deeds.via_of(conn, pid, inf_id_3) == "told",
    )

    # 4i. Reporting 'conspired' or 'pledged' fires deeds.react() and virtues.judge() ONCE
    ref_ldr = mk_soul(conn, "s4_ref_ldr", year, room=room)
    ref_rec = mk_soul(conn, "s4_ref_rec", year, room=room)
    ref_tgt = mk_soul(conn, "s4_ref_tgt", year, room=room, values=("Honest", "Loyal"))
    d_ref_c = deeds.record(
        conn, "conspired", ref_ldr, partner_ids=[ref_rec], victim_id=ref_tgt,
        place_id=room, fort_id=fort, minute=now_min + 84,
        since_year=year, ref_id="plt_pdp_s4_ref", deed_id="pdp_s4_ref_c",
    )
    deeds.learn(conn, ref_tgt, d_ref_c, "told", now_min + 85, queue=False)
    ref_es = V.esteem_row(conn, ref_tgt, ref_ldr)["score"]

    c_ldr = mk_soul(conn, "s4_c_ldr", year, room=room)
    c_rec = mk_soul(conn, "s4_c_rec", year, room=room)
    c_tgt = mk_soul(conn, "s4_c_tgt", year, room=room, values=("Honest", "Loyal"))
    c_wit = mk_soul(conn, "s4_c_wit", year, room=room)
    c_pid = plots.create_plot(
        conn, kind="kill", aim="poison", leader_id=c_ldr, target_id=c_tgt,
        court_id=fort, started_min=now_min + 86, place_id=room,
    )
    plots.add_member(
        conn, c_pid, c_rec, "recruit", job="cupbearer",
        since_min=now_min + 87, place_id=room,
    )
    d_c_id = f"deed_conspired_{c_pid}_{c_rec}"
    deeds.learn(conn, c_wit, d_c_id, "saw", now_min + 87, feel=False, queue=False)
    deed_witness._tell(
        conn, c_wit, deeds.get(conn, d_c_id), [c_ldr, c_rec],
        now_min + 88, live=None,
    )

    p_ldr = mk_soul(conn, "s4_p_ldr", year, room=room)
    p_sup = mk_soul(conn, "s4_p_sup", year, room=room)
    p_tgt = mk_soul(conn, "s4_p_tgt", year, room=room, values=("Honest", "Loyal"))
    p_wit = mk_soul(conn, "s4_p_wit", year, room=room)
    p_pid = plots.create_plot(
        conn, kind="kill", aim="poison", leader_id=p_ldr, target_id=p_tgt,
        court_id=fort, started_min=now_min + 89, place_id=room,
    )
    plots.add_member(
        conn, p_pid, p_sup, "supporter", since_min=now_min + 90, place_id=room,
    )
    d_p_id = f"deed_pledged_{p_pid}_{p_sup}"
    deeds.learn(conn, p_wit, d_p_id, "saw", now_min + 90, feel=False, queue=False)
    deed_witness._tell(
        conn, p_wit, deeds.get(conn, d_p_id), [p_sup, p_ldr],
        now_min + 91, live=None,
    )
    check(
        "4i.Reporting 'conspired' or 'pledged' reacts ONCE (-30/-25, single virtues.judge move)",
        get_score(conn, "OPINION_OF", c_tgt, c_ldr) == -30
        and get_score(conn, "TRUST_OF", c_tgt, c_ldr) == -25
        and ref_es < 0
        and V.esteem_row(conn, c_tgt, c_ldr)["score"] == ref_es
        and deeds.via_of(conn, c_tgt, f"deed_plot_begun_{c_pid}") == "told"
        and get_score(conn, "OPINION_OF", p_tgt, p_sup) == -30
        and get_score(conn, "TRUST_OF", p_tgt, p_sup) == -25
        and get_score(conn, "OPINION_OF", p_tgt, p_ldr) == 0
        and V.esteem_row(conn, p_tgt, p_ldr)["score"] == 0
        and deeds.via_of(conn, p_tgt, f"deed_plot_begun_{p_pid}") == ""  # ring compartmentalised
        and deeds.via_of(conn, p_tgt, d_p_id) == "told",
        f"c=({get_score(conn, 'OPINION_OF', c_tgt, c_ldr)},"
        f"{get_score(conn, 'TRUST_OF', c_tgt, c_ldr)},"
        f"{V.esteem_row(conn, c_tgt, c_ldr)['score']} vs {ref_es}) "
        f"p=({get_score(conn, 'OPINION_OF', p_tgt, p_sup)},"
        f"{get_score(conn, 'OPINION_OF', p_tgt, p_ldr)},"
        f"{V.esteem_row(conn, p_tgt, p_ldr)['score']})",
    )

    # 4j. A plot leader cannot mint a self-informing deed on their own plot
    self_inf = plots.record_informed(
        conn, c_pid, c_ldr, c_tgt, minute=now_min + 92, place_id=room,
    )
    check(
        "4j.plots.record_informed rejects informer_cid == leader_id (no self-informing deed)",
        self_inf is None
        and deeds.get(conn, f"deed_informed_{c_pid}_{c_ldr}") is None,
        str(self_inf),
    )


def section_5_schemer_reveal(conn, year, pid, fort, room, now_min):
    print("\n5. Dossier hidden-trait reveal (_deed_known_hidden -> 'Schemer')")
    schemer_lead = mk_soul(
        conn, "s5_lead", year, room=room, hidden=("Schemer", "Ambitious")
    )
    schemer_partner = mk_soul(
        conn, "s5_partner", year, room=room, hidden=("Schemer",)
    )
    non_schemer = mk_soul(conn, "s5_plain", year, room=room, hidden=())
    stranger_schemer = mk_soul(
        conn, "s5_stranger", year, room=room, hidden=("Schemer",)
    )
    target = mk_soul(conn, "s5_target", year, room=room)

    d_pb = deeds.record(
        conn, "plot_begun", schemer_lead, victim_id=target,
        place_id=room, fort_id=fort, minute=now_min + 90,
        since_year=year, ref_id="plt_pdp_s5_a", deed_id="pdp_s5_pb",
    )
    d_cs = deeds.record(
        conn, "conspired", non_schemer, partner_ids=[schemer_partner],
        victim_id=target, place_id=room, fort_id=fort, minute=now_min + 91,
        since_year=year, ref_id="plt_pdp_s5_b", deed_id="pdp_s5_cs",
    )
    d_unk = deeds.record(
        conn, "plot_begun", stranger_schemer, victim_id=target,
        place_id=room, fort_id=fort, minute=now_min + 92,
        since_year=year, ref_id="plt_pdp_s5_c", deed_id="pdp_s5_unk",
    )

    check(
        "5a.'Schemer' hidden before lord learns conspiracy deed",
        player_api._deed_known_hidden(pid, schemer_lead, ["Schemer"]) == []
        and player_api._deed_known_hidden(pid, schemer_partner, ["Schemer"]) == [],
    )

    deeds.learn(conn, pid, d_unk, "saw_unknown", now_min + 93, feel=False, queue=False)
    check(
        "5b.saw_unknown never reveals 'Schemer'",
        player_api._deed_known_hidden(pid, stranger_schemer, ["Schemer"]) == [],
    )

    deeds.learn(conn, pid, d_pb, "told", now_min + 94, feel=False, queue=False)
    deeds.learn(conn, pid, d_cs, "saw", now_min + 95, feel=False, queue=False)
    check(
        "5c.told plot_begun does NOT reveal 'Schemer', while saw conspired (partner) DOES",
        player_api._deed_known_hidden(pid, schemer_lead, ["Schemer"]) == []
        and player_api._deed_known_hidden(pid, schemer_partner, ["Schemer"])
        == ["Schemer"],
    )
    conn.execute(
        "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
        {"p": pid, "d": d_pb},
    )
    deeds.learn(conn, pid, d_pb, "saw", now_min + 96, feel=False, queue=False)
    check(
        "5c2.the same plot_begun deed learned by 'saw' DOES reveal 'Schemer'",
        player_api._deed_known_hidden(pid, schemer_lead, ["Schemer"]) == ["Schemer"],
    )
    check(
        "5d.never stamps 'Schemer' onto a soul who does not hold 'Schemer' in hidden_traits",
        player_api._deed_known_hidden(pid, non_schemer, []) == []
        and player_api._deed_known_hidden(pid, non_schemer, ["Adulterer"]) == [],
    )


def section_6_treason_and_counterplay(conn, year, fort, room, now_min):
    """C3 Part 1: treason is the plot deeds' crime, the press and the
    counterplay hooks work on the one store, and a pledge exposes only the
    supporter."""
    print("\n6. C3: treason, pressing a plot deed, the counterplay hooks")
    from db import justice_model as jm

    check(
        "6a.treason is a GRAVE crime at capital severity; plot_begun is its case kind",
        (jm.spec_or_none("treason") or {}).get("class") == jm.GRAVE_CLASS
        and jm.spec_or_none("treason")["severity"] == jm.CAPITAL_SEVERITY
        and deeds.CASE_KINDS.get("treason") == "plot_begun"
        and deeds.KINDS["conspired"][1] == "treason"
        and deeds.KINDS["pledged"][1] == "treason",
    )

    def mk_plot(tag, t0):
        ldr = mk_soul(conn, f"{tag}_ldr", year, room=room)
        rec = mk_soul(conn, f"{tag}_rec", year, room=room)
        sup = mk_soul(conn, f"{tag}_sup", year, room=room)
        tgt = mk_soul(conn, f"{tag}_tgt", year, room=room)
        p = plots.create_plot(
            conn, kind="kill", aim="poison", leader_id=ldr, target_id=tgt,
            court_id=fort, started_min=t0, place_id=room,
        )
        plots.add_member(conn, p, rec, "recruit", since_min=t0 + 1, place_id=room)
        plots.add_member(conn, p, sup, "supporter", since_min=t0 + 2, place_id=room)
        return p, ldr, rec, sup, tgt

    p1, ldr, rec, sup, tgt = mk_plot("s6a", now_min)
    begun, cons, pled = (f"deed_plot_begun_{p1}", f"deed_conspired_{p1}_{rec}",
                         f"deed_pledged_{p1}_{sup}")
    check(
        "6b.exposed_doers_of_deed: a pledge exposes the supporter only; a pact both doers",
        plots.exposed_doers_of_deed(conn, deeds.get(conn, pled)) == [sup]
        and sorted(plots.exposed_doers_of_deed(conn, deeds.get(conn, cons))) == sorted([ldr, rec])
        and plots.exposed_doers_of_deed(conn, None) == [],
    )
    found = plots.undiscovered_plot_deeds(conn, tgt, fort)
    mine = [f for f in found if f["plot"]["id"] == p1]
    check(
        "6c.undiscovered_plot_deeds lists the unknown deeds outer ring first; a member investigator finds nothing",
        len(mine) == 1 and mine[0]["deed_ids"] == [pled, cons, begun]
        and not [f for f in plots.undiscovered_plot_deeds(
            conn, tgt, fort, exclude_member_cid=sup) if f["plot"]["id"] == p1],
        str(mine[0]["deed_ids"] if mine else found),
    )
    deeds.learn(conn, tgt, pled, "told", now_min + 5, feel=False, queue=False)
    left = [f for f in plots.undiscovered_plot_deeds(conn, tgt, fort)
            if f["plot"]["id"] == p1]
    check(
        "6d.a deed the ruler learned is no longer undiscovered",
        len(left) == 1 and left[0]["deed_ids"] == [cons, begun],
    )

    # pressing a pledge: the supporter only, never the ringleader
    case_p = deeds.press(conn, tgt, pled, now_min + 6, against=ldr)
    kase = je.case_of(conn, case_p) if case_p else None
    check(
        "6e.pressing a pledge charges the supporter, never the ringleader; he leaves the ring",
        bool(kase) and kase["crime"] == "treason" and kase["accused_id"] == sup
        and sup not in [m["cid"] for m in plots.members_of(conn, p1)]
        and ldr in [m["cid"] for m in plots.members_of(conn, p1)],
        str(kase),
    )

    # pressing a pact: two doers, two cases
    deeds.learn(conn, tgt, cons, "saw", now_min + 7, feel=False, queue=False)
    c_rec = deeds.press(conn, tgt, cons, now_min + 8, against=rec)
    c_ldr = deeds.press(conn, tgt, cons, now_min + 9)
    k_rec = je.case_of(conn, c_rec) if c_rec else None
    k_ldr = je.case_of(conn, c_ldr) if c_ldr else None
    check(
        "6f.pressing a pact charges recruit and leader on two cases; the leader charged = plot exposed",
        bool(k_rec) and bool(k_ldr) and c_rec != c_ldr
        and k_rec["accused_id"] == rec and k_ldr["accused_id"] == ldr
        and plots.get_plot(conn, p1)["state"] == "exposed",
        f"{k_rec} {k_ldr}",
    )

    # confrontation verdicts
    p2, ldr2, rec2, sup2, tgt2 = mk_plot("s6b", now_min + 20)
    cons2 = f"deed_conspired_{p2}_{rec2}"
    begun2 = f"deed_plot_begun_{p2}"
    deeds.learn(conn, tgt2, cons2, "told", now_min + 25, feel=False, queue=False)
    r_deny = plots.on_plot_deed_confronted(conn, cons2, tgt2, rec2, "deny", minute=now_min + 26)
    s0 = plots.get_plot(conn, p2)
    r_adm = plots.on_plot_deed_confronted(conn, cons2, tgt2, rec2, "admit", minute=now_min + 27)
    check(
        "6g.a denial thins secrecy; a recruit's admission removes him and teaches the lord the leader's beginning",
        r_deny["changed"] and s0["secrecy"] < plots.DEFAULT_SECRECY
        and r_adm["changed"] and r_adm["exposed_leader"]
        and rec2 not in [m["cid"] for m in plots.members_of(conn, p2)]
        and deeds.via_of(conn, tgt2, begun2) == "confessed"
        and (s0["detail_obj"].get("confronted_cids") or [rec2]) == [rec2],
        f"{r_deny} {r_adm}",
    )
    r_ldr = plots.on_plot_deed_confronted(conn, begun2, tgt2, ldr2, "admit", minute=now_min + 28)
    check(
        "6h.the leader's admission exposes the plot; an ended plot changes nothing",
        r_ldr["exposed_leader"] and plots.get_plot(conn, p2)["state"] == "exposed"
        and plots.on_plot_deed_confronted(conn, begun2, tgt2, ldr2, "admit", minute=now_min + 29) == {"changed": False},
    )

    # gaoled plotters
    p3, ldr3, rec3, sup3, tgt3 = mk_plot("s6c", now_min + 40)
    hit = plots.on_member_imprisoned(conn, sup3, tgt3, cause="treason", minute=now_min + 41)
    hit_l = plots.on_member_imprisoned(conn, ldr3, tgt3, cause="treason", minute=now_min + 42)
    check(
        "6i.a gaoled supporter leaves the ring; a gaoled leader ends the plot (exposed for treason)",
        hit == [p3] and sup3 not in [m["cid"] for m in plots.members_of(conn, p3)]
        and hit_l == [p3] and plots.get_plot(conn, p3)["state"] == "exposed"
        and plots.on_member_imprisoned(conn, ldr3, tgt3, cause="treason") == [],
    )


def main():
    print("=== plot_deeds_probe (Epic C, Phase C1 Part 2) ===", flush=True)
    section_1_catalogue()

    src_db = ph.resolve_src_db(BACKEND)
    if not os.path.exists(src_db):
        print(f"SKIP: source world not found at {src_db}", flush=True)
        sys.exit(0)
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.gettempdir()
    work_dir = tempfile.mkdtemp(prefix="plot_deeds_probe_", dir=work_root)
    db_path = ph.fresh_world(work_dir, src_db, "world")
    db, conn = ph.open_world(db_path)
    try:
        je.configure(conn)
        de.ensure_schema(conn)
        deeds.configure(conn)
        plots.configure(conn)
        post_engine.configure(conn)
        player_api.configure(conn)

        d0, m0 = de.game_clock(conn)
        check("0.world has a game clock", d0 is not None)
        if d0 is None:
            finish()
        year = d0.year
        now_min = d0.toordinal() * 1440 + int(m0 or 600)

        pid = (
            one(
                conn,
                "MATCH (p:Character) WHERE 'Player' IN p.roles "
                "RETURN p.id ORDER BY p.id LIMIT 1",
            )
            or [""]
        )[0]
        check("0.world has a Player character", bool(pid), str(pid))
        fort, room, _of, _or = find_lord_keep(conn, pid)
        check("0.world has a keep room to stage in", bool(fort and room), f"{fort}/{room}")
        if not (pid and fort and room):
            finish()

        section_2_recording_and_prose(conn, year, fort, room, now_min)
        section_3_reactions_and_esteem(conn, year, fort, room, now_min + 200)
        section_4_witness_and_speed_of_word(conn, year, pid, fort, room, now_min + 400)
        section_5_schemer_reveal(conn, year, pid, fort, room, now_min + 600)
        section_6_treason_and_counterplay(conn, year, fort, room, now_min + 800)
    finally:
        ph.close_world(db, conn)
    finish()


if __name__ == "__main__":
    main()
