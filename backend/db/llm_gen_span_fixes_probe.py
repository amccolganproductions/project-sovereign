"""Targeted probe for llm-gen-span fixes (#1, #20, #13, #8, #23, #15)."""
import http.server
import json
import os
import sys
import threading

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import kuzu
from db import drama_engine, physique, population_engine as PE, span_engine, travel_routing, world_paths
import llm_util
import player_api
import span_api

CHECKS = []


def check(name, cond, detail=""):
    CHECKS.append((name, bool(cond), detail))
    tag = "PASS" if cond else "FAIL"
    print(f"[{tag}] {name}" + (f" :: {detail}" if detail else ""))


def _test_proxy_bypass_and_enrichment():
    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            if self.path == "/health":
                body = json.dumps({"status": "ok"}).encode()
            elif self.path == "/props":
                body = json.dumps({"total_slots": 2}).encode()
            elif self.path == "/v1/models":
                body = json.dumps({"object": "list", "data": [{"id": "default", "object": "model"}]}).encode()
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    proxy_keys = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")
    saved = {k: os.environ.get(k) for k in proxy_keys}
    try:
        for k in proxy_keys:
            os.environ[k] = "http://127.0.0.1:9"

        # urllib proxy bypass
        with llm_util.local_urllib_open(f"http://127.0.0.1:{port}/health", timeout=2.0) as r:
            u_ok = r.status == 200 and json.loads(r.read().decode()).get("status") == "ok"
        check("proxy_bypass_urllib", u_ok)

        # httpx proxy bypass
        with llm_util.local_httpx_client(timeout=2.0) as hc:
            hr = hc.get(f"http://127.0.0.1:{port}/props")
            h_ok = hr.status_code == 200 and hr.json().get("total_slots") == 2
        check("proxy_bypass_httpx", h_ok)

        # OpenAI client proxy bypass
        cli = llm_util.local_openai_client(base_url=f"http://127.0.0.1:{port}/v1", api_key="not-needed")
        models = cli.models.list()
        check("proxy_bypass_openai", any(m.id == "default" for m in models.data))

        # Port listening guard (prevents duplicate llama-server launch)
        check("port_listening_true", PE._port_listening("127.0.0.1", port))
        check("port_listening_false", not PE._port_listening("127.0.0.1", 9, timeout=0.2))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        srv.shutdown()
        srv.server_close()

    # Enrichment failure status must not claim "2/2" cleanly when calls fail
    class _FailingClient:
        class _Chat:
            class _Completions:
                def create(self, *a, **kw):
                    raise RuntimeError("proxy refused")
            completions = _Completions()
        chat = _Chat()

    class _DummyChar:
        def __init__(self, cid, name):
            self.id = cid
            self.name = name
            self.gender = "Male"
            self.age = 28
            self.roles = ["Courtier"]
            self.is_noble = False
            self.title_tier = None
            self.sexuality = "Heterosexual"
            self.visible_traits = ["Calm"]
            self.physical_traits = []
            self.hidden_traits = []
            self.values = ["Honest"]
            self.physique = ""
            self.religion_id = "rel_catholic"
            self.secret = ""
            self.goals = []
            self.twin_ids = []

    class _RecProgress:
        def __init__(self):
            self.msgs = []
        def report(self, stage, pct, msg):
            self.msgs.append((stage, pct, msg))

    c1, c2 = _DummyChar("c_fail_1", "Aldric"), _DummyChar("c_fail_2", "Bram")
    prog = _RecProgress()
    PE.enrich_groups_concurrent(
        _FailingClient(),
        [([{"char": c1, "role": "Courtier"}, {"char": c2, "role": "Courtier"}], "sys", "ind")],
        {c1.id: [], c2.id: []},
        prog,
        max_workers=1,
    )
    last_msg = prog.msgs[-1][2] if prog.msgs else ""
    check(
        "enrichment_failure_status_honest",
        ("failed" in last_msg.lower() or "fell back" in last_msg.lower()) and "0/2" in last_msg,
        f"last_msg={last_msg!r}",
    )


def _test_vampire_eyes():
    sheet = physique.roll_physique("vamp_probe_1", "Male", 30, ["Strong"])
    sheet["eye_colour"] = "blue"
    stamped = json.loads(physique.stamp_vampire_eyes_json(json.dumps(sheet), hidden_traits=["Vampire"]))
    check("vampire_eyes_stamped", stamped.get("eye_colour") == physique._VAMPIRE_EYES_VALUE,
          f"got={stamped.get('eye_colour')!r}")

    # Harmonisation must not overwrite vampire blood-red eyes with parent's blue eyes
    par_sheet = physique.roll_physique("vamp_par_1", "Female", 52, [])
    par_sheet["eye_colour"] = "blue"
    v_sheet = dict(stamped)
    physique.harmonise_sheets(
        {"vamp_probe_1": v_sheet},
        {"vamp_probe_1": ["vamp_par_1"]},
        fixed={"vamp_par_1": par_sheet},
        info={
            "vamp_probe_1": {"sex": "Male", "age": 30, "traits": ["Strong", "Vampire"]},
            "vamp_par_1": {"sex": "Female", "age": 52, "traits": []},
        },
    )
    check("vampire_eyes_survive_harmonise", v_sheet.get("eye_colour") == physique._VAMPIRE_EYES_VALUE,
          f"got={v_sheet.get('eye_colour')!r}")

    # _physique_line passes hidden_traits so blood-red reaches enrichment canon
    class _VChar:
        id = "vamp_probe_1"
        gender = "Male"
        age = 30
        physical_traits = ["Strong"]
        hidden_traits = ["Vampire"]
        physique = json.dumps(sheet)  # even if sheet still had blue

    line = PE._physique_line(_VChar())
    check("vampire_physique_line_blood_red", physique._VAMPIRE_EYES_VALUE in line, f"line={line!r}")

    # reconcile_prose_to_sheet fixes mortal eye prose on a vampire sheet
    fixed_prose, fixes = physique.reconcile_prose_to_sheet(
        "A tall man with bright blue eyes and dark hair.", stamped
    )
    check(
        "vampire_prose_eye_reconciled",
        "blood-red eyes" in fixed_prose and "blue eyes" not in fixed_prose and any(f[0] == "eye_colour" for f in fixes),
        f"prose={fixed_prose!r} fixes={fixes!r}",
    )


def _test_living_parent_guard():
    check("living_kin_rule_in_prompt", "5d. living_kin:" in PE.ADULT_FIELD_RULES)

    class _P:
        def __init__(self, cid, name, gender="Female", age=48, is_dead=False):
            self.id = cid
            self.name = name
            self.gender = gender
            self.age = age
            self.is_dead = is_dead
            self.roles = ["Courtier"]
            self.is_noble = True
            self.title_tier = None
            self.sexuality = "Heterosexual"
            self.visible_traits = ["Calm"]
            self.physical_traits = []
            self.hidden_traits = []
            self.values = ["Honest"]
            self.physique = ""
            self.religion_id = "rel_catholic"

    child = _P("child_lp", "Osric", gender="Male", age=24)
    mum = _P("mum_lp", "Edith", gender="Female", age=48, is_dead=False)
    dad = _P("dad_lp", "Godwin", gender="Male", age=51, is_dead=True)
    rmap = {
        child.id: [
            {"char": mum, "relation": "Mother", "is_friend": False, "is_rival": False, "is_crush": False},
            {"char": dad, "relation": "Father", "is_friend": False, "is_rival": False, "is_crush": False},
        ]
    }
    prof = PE._build_profile({"char": child, "role": "Courtier"}, rmap)
    check(
        "living_kin_profile_populated",
        prof.get("living_kin") == ["Mother: Edith"] and getattr(child, "_living_parents", set()) == {"mother"},
        f"living_kin={prof.get('living_kin')!r}",
    )

    bad_sec = "Ever since my mother died three winters ago, I kept the silver cup hidden."
    guarded = PE._guard_secret(child, bad_sec)
    check("living_mother_secret_replaced", guarded != bad_sec and "mother died" not in guarded.lower(),
          f"guarded={guarded!r}")

    ok_sec = "I owe the blacksmith four shillings from last autumn and hid the tally."
    kept = PE._guard_secret(child, ok_sec)
    check("unrelated_secret_kept", kept == ok_sec, f"kept={kept!r}")


def _test_span_npc_picks_strip(conn):
    pid = span_engine.player_id(conn)
    st = span_engine.load(conn)
    st["open_span"] = {
        "id": "span_probe_leak",
        "pid": pid,
        "lord_id": pid,
        "fort_id": "",
        "league": [],
        "start_day": 389000,
        "start_min": 480,
        "days": 7,
        "done": 1,
        "slots": [],
        "npc_picks": {"npc_secret_1": {"pursuit": "undermine", "aim": "ruin the steward"}},
        "plan_notes_written": [],
        "edge_totals": {},
        "skill_gains": {},
        "beat_log": [],
        "petitions": [],
        "flirt_triumphs": [],
        "home_deeds_count": 0,
        "home_deed_lines": [],
        "wakes": dict(span_engine.DEFAULT_WAKES),
        "headlines": [],
        "wake": None,
        "status": "open",
        "prisoner": False,
    }
    span_engine.save(conn, st)

    # DB still holds npc_picks
    db_op = span_engine.load(conn).get("open_span") or {}
    check("span_db_keeps_npc_picks", "npc_picks" in db_op and "npc_secret_1" in db_op["npc_picks"])

    # intent() strips npc_picks
    res_intent = span_engine.intent(conn, pid)
    check("span_intent_strips_npc_picks",
          isinstance(res_intent.get("open_span"), dict) and "npc_picks" not in res_intent["open_span"])

    # begin() error path ("already open") strips npc_picks
    res_begin_err = span_engine.begin(conn, pid, 7)
    check("span_begin_error_strips_npc_picks",
          not res_begin_err.get("ok") and isinstance(res_begin_err.get("open_span"), dict)
          and "npc_picks" not in res_begin_err["open_span"])

    # carry_on() strips npc_picks
    res_carry = span_engine.carry_on(conn, pid)
    check("span_carry_on_strips_npc_picks",
          isinstance(res_carry.get("span"), dict) and "npc_picks" not in res_carry["span"])

    # stop() strips npc_picks
    res_stop = span_engine.stop(conn, pid)
    check("span_stop_strips_npc_picks",
          res_stop.get("ok") and isinstance(res_stop.get("span"), dict)
          and "npc_picks" not in res_stop["span"])

    # span_api helper strips nested history/open_span/span too
    sanitized = span_engine.strip_private_span({
        "ok": True,
        "span": {"id": "a", "npc_picks": {"x": 1}},
        "open_span": {"id": "b", "npc_picks": {"y": 2}},
        "history": [{"id": "c", "npc_picks": {"z": 3}}],
    })
    check(
        "span_strip_helper_all_fields",
        "npc_picks" not in sanitized["span"]
        and "npc_picks" not in sanitized["open_span"]
        and "npc_picks" not in sanitized["history"][0],
    )


def _test_chapel_confession_beat(conn):
    res = conn.execute("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1")
    assert res.has_next(), "No Fortification found in world"
    fort_id = res.get_next()[0]
    drama_engine._confess_beat_sweep.clear()
    err = None
    try:
        drama_engine._tick_chapel_confession(conn, fort_id)
    except Exception as exc:
        err = exc
    check("drama_chapel_confession_no_tuple_crash", err is None, f"err={err!r}")


def _test_keep_origin_travel(conn):
    # Find two distinct Fortifications/Settlements
    res = conn.execute(
        "MATCH (l:LocationNode) WHERE l.type IN ['Fortification', 'Settlement', 'Village'] "
        "RETURN l.id, l.name, l.type ORDER BY l.id"
    )
    locs = []
    while res.has_next():
        locs.append(res.get_next())
    fort = next((l for l in locs if l[2] == "Fortification"), None)
    other = next((l for l in locs if fort and l[0] != fort[0]), None)
    assert fort and other, "Need at least one Fortification and one other location"

    # Build RouteEngine BEFORE minting the Keep structure (simulating lazily-minted keep interior)
    eng = travel_routing.RouteEngine(conn)
    player_api.configure(conn, eng)

    keep_id = "loc_probe_lazy_keep"
    room_id = "loc_probe_lazy_keep_hall"
    # Kuzu Law #10: every STRING column explicitly non-NULL
    for nid, nname, ntype in ((keep_id, "Probe Keep", "Structure"), (room_id, "Probe Great Hall", "Room")):
        conn.execute(
            "CREATE (n:LocationNode {id: $id, name: $name, type: $t, "
            "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
            "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: '{}', "
            "footprint: '', visual_buildings: '', visual_roads: ''})",
            {"id": nid, "name": nname, "t": ntype},
        )
    conn.execute(
        "MATCH (f:LocationNode {id: $f}), (k:LocationNode {id: $k}) CREATE (f)-[:CONTAINS]->(k)",
        {"f": fort[0], "k": keep_id},
    )
    conn.execute(
        "MATCH (k:LocationNode {id: $k}), (r:LocationNode {id: $r}) CREATE (k)-[:CONTAINS]->(r)",
        {"k": keep_id, "r": room_id},
    )

    # Confirm Keep is NOT in eng.locations (the exact trigger for bug #15)
    check("keep_not_in_route_engine", eng.resolve_location(keep_id) is None)

    chain = player_api._chain_from(player_api._node(room_id))
    err = None
    trip = None
    try:
        trip = player_api.simple_trip(chain, other[0], mode="foot", engine=eng, hidden=frozenset())
    except Exception as exc:
        err = exc
    check(
        "keep_origin_simple_trip_succeeds",
        err is None and isinstance(trip, dict) and trip.get("route", {}).get("success") is True,
        f"err={err!r} trip_ok={trip.get('route', {}).get('success') if isinstance(trip, dict) else None}",
    )


def main():
    _test_proxy_bypass_and_enrichment()
    _test_vampire_eyes()
    _test_living_parent_guard()

    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        _test_span_npc_picks_strip(conn)
        _test_chapel_confession_beat(conn)
        _test_keep_origin_travel(conn)
    finally:
        conn.close()
        db.close()

    failed = [c for c in CHECKS if not c[1]]
    print(f"\nSummary: {len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed.")
    if failed:
        for name, _, detail in failed:
            print(f"  FAILED: {name} :: {detail}")
        sys.exit(1)


if __name__ == "__main__":
    main()
