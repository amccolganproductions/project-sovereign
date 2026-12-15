"""Commodities — Waves 2-5 Phase A7 probe (db/econ_deeds_probe.py).

Verifies the five non-crime lordly economy deeds:
  - open_granary (shows Compassionate, Generous)
  - hoard_in_dearth (betrays Compassionate, Generous)
  - claim_wreck (betrays Generous)
  - return_wreck (shows Generous, Honest)
  - ravage_lands (betrays Compassionate)

Checks:
  1. Catalogue & law: each kind is registered in deed_catalog.CATALOG,
     deed_catalog._ROWS, deeds.KINDS, deed_catalog.REACTIONS, with family
     'statecraft' and crime_key ''; deeds.law_of returns ('', '').
  2. Virtues map: virtues.DEED_VIRTUES covers every deed_catalog.CATALOG kind
     and maps the five kinds to their exact (shows, betrays) poles; all five
     are in virtues.DEED_VIRTUES_LIVE.
  3. Record & narration: each kind records via deeds.record with county_id,
     renders naturally for a knower via deeds.render_known (both 'told' past
     tense and 'saw' bare verb, naming the county), renders via
     deeds.render_secret, and renders a dated record line via deed_record.lines.
  4. Esteem judgement: virtues.judge (and deeds.learn -> react -> _esteem_judge)
     moves esteem in the expected direction for each kind's poles (and the
     axis mirror for opposite poles).

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe econ_deeds_probe
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import deed_catalog  # noqa: E402
from db import deed_record  # noqa: E402
from db import deeds  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import virtues as V  # noqa: E402

PASSED, FAILED = [], []

EXPECTED_VIRTUES = {
    "open_granary": (("Compassionate", "Generous"), ()),
    "hoard_in_dearth": ((), ("Compassionate", "Generous")),
    "claim_wreck": ((), ("Generous",)),
    "return_wreck": (("Generous", "Honest"), ()),
    "ravage_lands": ((), ("Compassionate",)),
}

EXPECTED_TOLD_PHRASES = {
    "open_granary": "opened the barns to the hungry of ",
    "hoard_in_dearth": "hoarded grain behind locked barns while ",
    "claim_wreck": "claimed the goods of a ship wrecked on the coast of ",
    "return_wreck": "restored the goods of a ship wrecked on the coast of ",
    "ravage_lands": "ravaged the lands of ",
}

EXPECTED_SAW_PHRASES = {
    "open_granary": "open the barns to the hungry of ",
    "hoard_in_dearth": "hoard grain behind locked barns while ",
    "claim_wreck": "claim the goods of a ship wrecked on the coast of ",
    "return_wreck": "restore the goods of a ship wrecked on the coast of ",
    "ravage_lands": "ravage the lands of ",
}


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def run(conn):
    deeds.ensure_schema(conn)

    # 1. Catalogue and virtues registration
    row_kinds = {r.kind for r in deed_catalog._ROWS}
    check("1a. DEED_VIRTUES covers every catalogue kind",
          set(V.DEED_VIRTUES) == set(deed_catalog.CATALOG),
          f"diff={set(V.DEED_VIRTUES) ^ set(deed_catalog.CATALOG)}")
    check("1b. REACTIONS covers every catalogue kind",
          set(deed_catalog.REACTIONS) == set(deed_catalog.CATALOG),
          f"diff={set(deed_catalog.REACTIONS) ^ set(deed_catalog.CATALOG)}")

    for kind, want_poles in sorted(EXPECTED_VIRTUES.items()):
        spec = deed_catalog.CATALOG.get(kind)
        check(f"1c. {kind} registered in CATALOG, _ROWS, and KINDS as non-crime statecraft",
              spec is not None
              and kind in row_kinds
              and deeds.KINDS.get(kind) == ("statecraft", "")
              and spec.family == "statecraft"
              and spec.crime_key == ""
              and spec.publicity == "public"
              and spec.salience > 0
              and bool(spec.render_line),
              f"spec={spec}")
        check(f"1d. {kind} DEED_VIRTUES entry matches spec and is live",
              V.DEED_VIRTUES.get(kind) == want_poles
              and kind in V.DEED_VIRTUES_LIVE,
              f"got={V.DEED_VIRTUES.get(kind)}, want={want_poles}")
        want_roles = ("actor", "victim") if kind == "ravage_lands" else ("actor",)
        want_subj = ("victim",) if kind == "ravage_lands" else ()
        check(f"1e. {kind} REACTIONS entry has statecraft/state and expected roles/subjects",
              spec.weigh == "statecraft"
              and spec.sides == "state"
              and spec.roles == want_roles
              and spec.subjects == want_subj
              and deed_catalog.REACTIONS.get(kind) == (want_subj, "statecraft", "state", ()),
              f"spec={spec}, react={deed_catalog.REACTIONS.get(kind)}")

    # 2. Pick a real county and living non-player souls in the world copy
    _cr = ph.rows(conn,
                  "MATCH (l:LocationNode) WHERE l.type = 'County' "
                  "RETURN l.id, l.name ORDER BY l.id LIMIT 1")
    crow = _cr[0] if _cr else None
    check("2a. found a County LocationNode in world copy",
          bool(crow and crow[0] and crow[1]), str(crow))
    if not crow:
        return
    county_id, county_name = crow[0], crow[1]

    souls = ph.rows(conn,
                    "MATCH (c:Character) "
                    "WHERE NOT 'Player' IN c.roles "
                    "AND coalesce(c.is_dead, false) = false "
                    "RETURN c.id, c.name ORDER BY c.id LIMIT 8")
    check("2b. found living non-player characters", len(souls) >= 6,
          f"count={len(souls)}")
    if len(souls) < 6:
        return

    actor_id, actor_name = souls[0][0], souls[0][1]
    knower_id = souls[1][0]
    # crime-flow H: deeds.known_by hides a deed learned after the world's "now", so the fixture's
    # deeds (now_min + up to ~1000 minutes) are laid a day back, within the world's past
    now_min = max(1440 * 400, deeds._now(conn) or (1440 * 400)) - 1440

    # 3. Record each kind via deeds.record and verify narration for a knower
    for i, kind in enumerate(sorted(EXPECTED_VIRTUES)):
        m = now_min + (i + 1) * 60
        ck, forum = deeds.law_of(conn, kind, county_id=county_id)
        check(f"3a. {kind} law_of is no crime",
              (ck, forum) == ("", ""), f"got={(ck, forum)}")

        did = deeds.record(conn, kind, actor_id, county_id=county_id, minute=m)
        d = deeds.get(conn, did) if did else None
        check(f"3b. {kind} records via deeds.record with county_id",
              bool(did and d and d["kind"] == kind
                   and d["crime_key"] == ""
                   and d["county_id"] == county_id),
              f"did={did}, d={d}")
        if not d:
            continue

        conn.execute(
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->() DELETE r",
            {"c": knower_id},
        )
        deeds.learn(conn, knower_id, did, "told", minute=m, feel=False,
                    queue=False)
        told_line = deeds.render_known(
            conn, knower_id, d, "told", m,
            namer=lambda c: actor_name if c == actor_id else "someone")
        saw_line = deeds.render_known(
            conn, knower_id, d, "saw", m,
            namer=lambda c: actor_name if c == actor_id else "someone")
        sec_line = deeds.render_secret(conn, actor_id, d)
        rec_lines = deed_record.lines(conn, knower_id, [did])

        want_told = EXPECTED_TOLD_PHRASES[kind] + county_name
        want_saw = EXPECTED_SAW_PHRASES[kind] + county_name
        check(f"3c. {kind} render_known ('told') names actor and county in past tense",
              told_line.startswith("You were told that ")
              and actor_name in told_line
              and want_told in told_line,
              f"got={told_line!r}, want={want_told!r}")
        check(f"3d. {kind} render_known ('saw') names actor and county in bare verb",
              saw_line.startswith("You saw ")
              and actor_name in saw_line
              and want_saw in saw_line,
              f"got={saw_line!r}, want={want_saw!r}")
        check(f"3e. {kind} render_secret and deed_record.lines render non-empty",
              bool(sec_line and county_name in sec_line
                   and rec_lines and county_name in rec_lines[0]),
              f"sec={sec_line!r}, rec={rec_lines!r}")

        want_stance = ("approving" if kind in ("open_granary", "return_wreck")
                       else "against")
        st_row = deeds.stance_of(conn, knower_id, did)
        act_st = deeds.stance_of(conn, actor_id, did)
        klines = deeds.known_lines(conn, knower_id, present_ids=[actor_id], now=m)
        check(f"3f. {kind} knower takes stance {want_stance!r} by rule (actor takes '')",
              st_row.get("stance") == want_stance
              and st_row.get("stance_by") == "rule"
              and st_row.get("stance_why") == "virtue"
              and (act_st.get("stance") or "") == "",
              f"knower={st_row}, actor={act_st}")
        check(f"3g. {kind} is speakable via deeds.known_lines with stance narration",
              bool(klines
                   and any(want_told in ln and deeds.STANCE_WORDS[want_stance] in ln
                           for ln in klines)),
              f"klines={klines!r}")

    # 3h. ravage_lands with victim_id (the ravaged county's lord) keeps victim and gives aggrieved stance
    victim_id = souls[2][0]
    m_rav = now_min + 600
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->() DELETE r",
        {"c": victim_id},
    )
    did_rav_v = deeds.record(conn, "ravage_lands", actor_id, victim_id=victim_id,
                             county_id=county_id, minute=m_rav)
    d_rav_v = deeds.get(conn, did_rav_v) if did_rav_v else None
    inv_rav_v = deeds.involved(conn, did_rav_v) if did_rav_v else []
    deeds.learn(conn, victim_id, did_rav_v, "told", minute=m_rav, feel=False,
                queue=False)
    v_st = deeds.stance_of(conn, victim_id, did_rav_v)
    v_klines = deeds.known_lines(conn, victim_id, present_ids=[actor_id], now=m_rav)
    check("3h. ravage_lands with victim_id keeps victim role and gives aggrieved party stance in known_lines",
          bool(d_rav_v and d_rav_v.get("victim_id") == victim_id
               and (victim_id, "victim") in inv_rav_v
               and v_st.get("stance") == "aggrieved"
               and v_klines
               and any(deeds.STANCE_WORDS["aggrieved"] in ln for ln in v_klines)),
          f"d={d_rav_v}, inv={inv_rav_v}, v_st={v_st}, v_klines={v_klines!r}")

    # 4. Esteem judgement via virtues.judge and deeds.learn -> react
    judge_cases = [
        ("open_granary", ["Compassionate", "Generous"], 2 * V.ESTEEM_STEP,
         ("up:Compassionate", "up:Generous")),
        ("open_granary", ["Callous", "Greedy"], -2 * V.ESTEEM_STEP,
         ("down:Callous", "down:Greedy")),
        ("hoard_in_dearth", ["Compassionate", "Generous"], -2 * V.ESTEEM_STEP,
         ("down:Compassionate", "down:Generous")),
        ("claim_wreck", ["Generous"], -V.ESTEEM_STEP,
         ("down:Generous",)),
        ("return_wreck", ["Generous", "Honest"], 2 * V.ESTEEM_STEP,
         ("up:Generous", "up:Honest")),
        ("ravage_lands", ["Compassionate"], -V.ESTEEM_STEP,
         ("down:Compassionate",)),
    ]
    judge_knower = souls[2][0]
    judge_actor = souls[3][0]
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = []",
                 {"c": judge_knower})

    for idx, (kind, vals, want_delta, want_events) in enumerate(judge_cases):
        V.reset_tallies()
        conn.execute(
            "MATCH (x:Character {id: $a})-[e:ESTEEM_OF]->(y:Character {id: $b}) "
            "DELETE e", {"a": judge_knower, "b": judge_actor})
        conn.execute("MATCH (c:Character {id: $c}) SET c.values = $v",
                     {"c": judge_knower, "v": list(vals)})
        shows, betrays = V.DEED_VIRTUES[kind]
        res = V.judge(conn, judge_knower, judge_actor, shows, betrays,
                      V.W_FIRSTHAND, why=f"probe_{kind}_{idx}",
                      deed_id=f"probe_deed_{kind}_{idx}")
        row = V.esteem_row(conn, judge_knower, judge_actor)
        check(f"4a. virtues.judge({kind}, values={vals}) -> delta {want_delta}",
              res.get("esteem") == want_delta
              and row["score"] == want_delta
              and tuple(res.get("events") or ()) == want_events,
              f"res={res}, row={row}")

    # End-to-end through deeds.record + deeds.learn (react -> _esteem_judge)
    V.reset_tallies()
    live_knower = souls[4][0]
    live_actor = souls[5][0]
    conn.execute(
        "MATCH (x:Character {id: $a})-[e:ESTEEM_OF]->(y:Character {id: $b}) "
        "DELETE e", {"a": live_knower, "b": live_actor})
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.values = ['Compassionate', 'Generous'], "
        "c.visible_traits = []", {"c": live_knower})
    did_open = deeds.record(conn, "open_granary", live_actor,
                            county_id=county_id, minute=now_min + 900)
    deeds.learn(conn, live_knower, did_open, "saw", minute=now_min + 900,
                queue=False)
    score_after_open = V.esteem_row(conn, live_knower, live_actor)["score"]
    check("4b. deeds.learn('open_granary', 'saw') raises Compassionate+Generous knower's esteem",
          score_after_open == 2 * V.ESTEEM_STEP,
          f"score={score_after_open}")

    V.reset_tallies()
    did_hoard = deeds.record(conn, "hoard_in_dearth", live_actor,
                             county_id=county_id, minute=now_min + 960)
    deeds.learn(conn, live_knower, did_hoard, "saw", minute=now_min + 960,
                queue=False)
    score_after_hoard = V.esteem_row(conn, live_knower, live_actor)["score"]
    check("4c. deeds.learn('hoard_in_dearth', 'saw') lowers Compassionate+Generous knower's esteem",
          score_after_hoard == 0,
          f"score={score_after_hoard}")


def main():
    work = tempfile.mkdtemp(prefix="econ_deeds_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "econ_deeds_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
