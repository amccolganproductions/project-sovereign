"""Live emergent-drama soak & 30-day crime-pillar HTTP scenario (Wave 3).

Drives a copied world on an ephemeral port (NEVER :8000) with llama-server on :8080:
  --mode pulse       Real /api/idle/pulse (gap_s=5.2s) in the keep across N days
                     interleaved with daytime ticks and night sleep; reports LLM
                     decisions, play vs overnight deeds, affair privacy (known_by==2),
                     tracebacks, and damage_scan.
  --mode scenario30  30-day scripted HTTP run over all 5 Crime Depth epic pillars.
  --mode both        Runs both modes on separate fresh world copies.
"""
import argparse, collections, json, os, re, shutil, socket, sys, tempfile, time
from typing import Any, Dict, List, Optional
import kuzu

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import damage_scan as ds, drama_engine as de, scenario_harness as sh  # noqa: E402

NON_THEFT_CRIMES = frozenset({
    "forestalling", "false_measure", "smuggling", "burglary", "witchcraft",
    "poison", "poaching", "boundary", "murder", "slaying", "assault", "arson",
})
DRAMA_INTENTS = frozenset({
    "steal", "strike", "pick_lock", "seek_intimacy", "flirt", "begin_scheme",
    "begin_plot", "begin_depose_plot", "invent_tale", "bring_tale", "gossip",
    "bribe", "enter_uninvited", "listen_at_door", "confront_person",
})
_ACTOR_RE = re.compile(
    r"^(?:\[\d{2}:\d{2}:\d{2}\]\s+)?\[actor\] (?P<name>.+?): (?P<intent>[a-z_]+)"
    r"(?: \[target: (?P<target>[^\]]+)\])? -> (?P<applied>\S+)"
    r"(?: \((?P<reasoning>.*)\))?$"
)


def _listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", int(port))) == 0


def _resolve_source_world(world_arg: str, backend_dir: str) -> str:
    main_worlds = os.path.join(sh.find_main_checkout(backend_dir), "backend", "worlds")
    cands: List[str] = []
    if world_arg:
        aw = os.path.abspath(world_arg)
        cands += [os.path.dirname(aw) if aw.endswith(".kuzu") else aw, os.path.join(main_worlds, world_arg)]
    else:
        env_src = (os.environ.get("SOVEREIGN_PROBE_SRC_DB") or "").strip()
        if env_src:
            cands.append(os.path.dirname(env_src) if env_src.endswith(".kuzu") else env_src)
        cands += [os.path.join(main_worlds, n) for n in ("holloway-b56ab6", "ravenscrag-765635")]
        if os.path.isdir(main_worlds):
            cands += [os.path.join(main_worlds, n) for n in sorted(os.listdir(main_worlds))]
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "world.kuzu")):
            return c
    raise FileNotFoundError(f"World not found (arg={world_arg!r}, worlds={main_worlds})")


def _make_work_dir() -> str:
    base = (os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or "").strip()
    if base:
        os.makedirs(base, exist_ok=True)
    return tempfile.mkdtemp(prefix="sovereign_soak_", dir=base or None)


def _qrows(conn: kuzu.Connection, q: str, params: Optional[Dict[str, Any]] = None) -> List[List[Any]]:
    res, out = conn.execute(q, params or {}), []
    while res.has_next():
        out.append(res.get_next())
    return out


def _preboot_snapshot(world_dir: str) -> Dict[str, Any]:
    """Read-only inspection of the COPIED world before uvicorn opens it."""
    db = kuzu.Database(os.path.join(world_dir, "world.kuzu"), read_only=True)
    conn = kuzu.Connection(db)
    info: Dict[str, Any] = {"start_min": 0, "start_day_ord": 0, "player_id": "",
                            "player_fort_id": "", "travel_dest_id": "", "keep_targets": []}
    try:
        try:
            info["start_min"] = int(de.now_abs(conn) or 0)
            gdate, _ = de.game_clock(conn)
            info["start_day_ord"] = gdate.toordinal() if gdate else (info["start_min"] // 1440)
        except Exception:
            pass
        prow = _qrows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
        pid = info["player_id"] = prow[0][0] if prow else ""
        if pid:
            loc = _qrows(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
            fort_id = loc[0][0] if loc else ""
            for _ in range(4):  # Kuzu Law #3: walk CONTAINS upward
                up = _qrows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $id}) RETURN p.id, p.type ORDER BY p.id LIMIT 1", {"id": fort_id}) if fort_id else []
                if not up:
                    break
                fort_id = up[0][0]
                if up[0][1] == "Fortification":
                    break
            info["player_fort_id"] = fort_id
            dests = _qrows(conn, "MATCH (l:LocationNode) WHERE l.type = 'Settlement' AND l.id <> $f RETURN l.id ORDER BY l.id LIMIT 1", {"f": fort_id or ""})
            info["travel_dest_id"] = dests[0][0] if dests else ""
            cands = _qrows(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
                                 "AND coalesce(c.is_placeholder, false) = false AND c.dob IS NOT NULL AND c.dob < date('1048-01-01') "
                                 "RETURN c.id, c.name, coalesce(c.is_noble, false), coalesce(c.council_of, '') ORDER BY c.id LIMIT 80")
            cands.sort(key=lambda r: (0 if r[3] == pid else (1 if r[2] else 2), str(r[0])))
            info["keep_targets"] = [{"cid": r[0], "name": r[1], "is_noble": bool(r[2]), "councillor": r[3] == pid} for r in cands[:10]]
    finally:
        conn.close()
        db.close()
    return info


def _parse_backend_log(log_text: str, feed: List[Dict[str, Any]]) -> Dict[str, Any]:
    lines, log_decs, demotions = log_text.splitlines(), [], collections.Counter()
    for ln in lines:
        m = _ACTOR_RE.match(ln.strip())
        if m:
            log_decs.append({k: (m.group(k) or "").strip() for k in ("name", "intent", "target", "applied", "reasoning")})
        elif "brood by demotion" in ln:
            dm = re.search(r"brood by demotion\s*[-—]\s*([a-z_]+|intent '[^']*')", ln)
            demotions[dm.group(1) if dm else "other"] += 1
    decisions = [{k: (e.get(k) or "") for k in ("clock", "name", "cid", "intent", "target", "applied", "reasoning")}
                 for e in feed if isinstance(e, dict) and e.get("intent")] or log_decs
    drama = [d for d in decisions if d["intent"] in DRAMA_INTENTS]
    return {"decision_count": len(decisions), "log_actor_lines": len(log_decs),
            "intent_counts": dict(collections.Counter(d["intent"] for d in decisions).most_common()),
            "drama_decision_count": len(drama), "drama_decisions": drama[:40], "brood_by_demotion": dict(demotions),
            "tracebacks": sum(1 for ln in lines if ln.startswith("Traceback (most recent call last):")),
            "server_500s": sum(1 for ln in lines if " 500 Internal Server Error" in ln),
            "unbound_local": sum(1 for ln in lines if "UnboundLocalError" in ln)}


def _audit_world_db(world_dir: str, start_min: int, start_day_ord: int) -> Dict[str, Any]:
    """Read-only post-shutdown DB audit + damage_scan on the COPIED world."""
    db_path = os.path.join(world_dir, "world.kuzu")
    out: Dict[str, Any] = {
        "deeds_new": {}, "deeds_all": {}, "affair_privacy_new": {}, "affair_privacy_all": {},
        "thin_proof_judgements": 0, "cases_new": [], "non_theft_cases_new": [],
        "found_slain_cases": [], "shire_cases": [], "holy_wars_d1_7": 0, "holy_wars_d8_30": 0, "damage_scan": {},
    }
    db = kuzu.Database(db_path, read_only=True)
    conn = kuzu.Connection(db)
    try:
        def _by_origin(rows: List[List[Any]]) -> Dict[str, Dict[str, int]]:
            acc: Dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
            for _did, kind, origin, _m, _f in rows:
                acc[str(origin or "other")][str(kind or "unknown")] += 1
            return {k: dict(v.most_common()) for k, v in sorted(acc.items())}

        def _privacy(dids: List[str]) -> Dict[str, Any]:
            if not dids:
                return {"total": 0, "secret_2_only": 0, "caught_gt_2": 0, "secret_pct": None}
            kn: Dict[str, set] = {d: set() for d in dids}
            for did, cid in _qrows(conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed) "
                                         "WHERE d.id IN $ids RETURN d.id, c.id", {"ids": dids}):
                kn.setdefault(did, set()).add(cid)
            sec = sum(1 for s in kn.values() if len(s) == 2)
            return {"total": len(dids), "secret_2_only": sec,
                    "caught_gt_2": sum(1 for s in kn.values() if len(s) > 2),
                    "secret_pct": round(100.0 * sec / len(dids), 1)}

        try:
            drows = _qrows(conn, "MATCH (d:Deed) WHERE coalesce(d.part_of, '') = '' RETURN d.id, coalesce(d.kind, ''), "
                                 "coalesce(d.origin, ''), coalesce(d.minute, 0), coalesce(d.facts, '') ORDER BY d.minute, d.id")
            new_r = [r for r in drows if int(r[3] or 0) >= int(start_min)]
            out["deeds_all"], out["deeds_new"] = _by_origin(drows), _by_origin(new_r)
            out["affair_privacy_new"] = _privacy([r[0] for r in new_r if r[1] == "intimacy" and r[2] == "overnight"])
            out["affair_privacy_all"] = _privacy([r[0] for r in drows if r[1] == "intimacy" and r[2] == "overnight"])
            out["thin_proof_judgements"] = sum(1 for r in new_r if r[1] == "judgement" and "thin_proof" in str(r[4] or "").split(","))
        except Exception as exc:
            out["deed_query_error"] = str(exc)

        try:
            from db import justice_engine as je
            for cid, crime, court, state, mmin, detail in _qrows(
                conn, "MATCH (k:CaseNode) RETURN k.id, coalesce(k.crime, ''), coalesce(k.court, ''), coalesce(k.state, ''), "
                      "coalesce(k.minted_minute, 0), coalesce(k.detail, '') ORDER BY k.minted_minute, k.id"):
                rec: Dict[str, Any] = {"id": cid, "crime": crime, "court": court, "state": state, "minute": int(mmin or 0)}
                if rec["minute"] >= int(start_min):
                    out["cases_new"].append(rec)
                    if crime in NON_THEFT_CRIMES:
                        out["non_theft_cases_new"].append(rec)
                    if "found_slain" in str(detail or "") or crime in ("murder", "slaying", "poison"):
                        out["found_slain_cases"].append(rec)
                if state == "bound_over" or court == "shire":
                    try:
                        cobj = je.case_of(conn, cid)
                        if cobj:
                            rec.update(prosecution_weight=je.prosecution_weight(conn, cobj), hearsay_only=bool(je.hearsay_only(conn, cobj)))
                    except Exception:
                        pass
                    out["shire_cases"].append(rec)
        except Exception as exc:
            out["case_query_error"] = str(exc)

        try:
            for _wid, sday in _qrows(conn, "MATCH (w:WarNode) WHERE coalesce(w.cb, '') = 'cb_holy_war' OR coalesce(w.holy, false) = true "
                                           "RETURN w.id, coalesce(w.started_day, 0) ORDER BY w.started_day, w.id"):
                d = int(sday or 0) - int(start_day_ord)
                out["holy_wars_d1_7"] += 1 if 0 <= d <= 7 else 0
                out["holy_wars_d8_30"] += 1 if 8 <= d <= 30 else 0
        except Exception:
            pass
    finally:
        conn.close()
        db.close()
    out["damage_scan"] = ds.scan_world(db_path)
    return out


def _sleep_night(server: sh.ScenarioServer) -> None:
    for body in ({"wake_minute": 480, "go_to_bed": True}, {"wake_minute": 480}):
        try:
            server.post("/api/end-scene", body, timeout=120.0)
            return
        except Exception:
            pass
    server.tick(minutes=480, skip_idle=True)


def _check_church_calendar(server: sh.ScenarioServer) -> Dict[str, Any]:
    res: Dict[str, Any] = {"ok": False, "church_entries": [], "missing_town_name": []}
    try:
        cal = server.get("/api/calendar?days=35", timeout=60.0)
        server.get("/api/calendar/day", timeout=60.0)
        res["ok"] = True
        for m in re.finditer(r"court of the faith sits[^\"\\]{0,80}", json.dumps(cal, default=str), flags=re.IGNORECASE):
            snip = m.group(0)
            res["church_entries"].append(snip)
            if " in " not in snip and " at the county church" in snip.lower():
                res["missing_town_name"].append(snip)
    except Exception as exc:
        res["error"] = str(exc)
    return res


def run_pulse_soak(backend_dir: str, src_world: str, work_dir: str, *, days: int = 3,
                   pulses_per_day: int = 24, gap_s: float = 5.2, tick_min: int = 15,
                   tick_every: int = 2, port: Optional[int] = None) -> Dict[str, Any]:
    """Run live /api/idle/pulse emergent-drama soak across waking days + night sleep."""
    wdir = sh.copy_world(src_world, os.path.join(work_dir, "pulse"))
    pre, feed, pulses_done, seq = _preboot_snapshot(wdir), [], 0, 0
    with sh.ScenarioServer(backend_dir, wdir, port=port, probe=False, no_llm=False) as srv:
        srv.wait_llama(timeout_s=300.0)
        srv.room()
        for day in range(1, max(1, int(days)) + 1):
            print(f"[pulse] Day {day}/{days}: {pulses_per_day} pulses (gap={gap_s}s)", flush=True)
            day_p = 0
            while day_p < pulses_per_day:
                if pulses_done > 0 and gap_s > 0:
                    time.sleep(gap_s)
                resp = srv.post("/api/idle/pulse", {}, timeout=240.0)
                if isinstance(resp, dict) and resp.get("throttled"):
                    time.sleep(1.6)
                    continue
                day_p += 1
                pulses_done += 1
                try:
                    lg = srv.idle_log(seq)
                    seq = int(lg.get("seq", seq))
                    feed.extend(lg.get("entries") or [])
                except Exception:
                    pass
                if tick_every > 0 and (day_p % tick_every == 0):
                    srv.tick(minutes=tick_min)
            if day < days:
                _sleep_night(srv)
        log_text = srv.log_text()
    lm, dm = _parse_backend_log(log_text, feed), _audit_world_db(wdir, pre["start_min"], pre["start_day_ord"])
    checks = {"pulses_ran": pulses_done >= max(1, days * pulses_per_day),
              "zero_tracebacks": lm["tracebacks"] == 0 and lm["unbound_local"] == 0,
              "damage_scan_clean": dm["damage_scan"].get("kind") == "clean"}
    return {"mode": "pulse", "days": days, "pulses_done": pulses_done, "log": lm, "db": dm, "checks": checks}


def _poll_cases_and_board(srv: sh.ScenarioServer, seen: set, kinds: set, cb: Dict[str, Any]) -> None:
    try:
        for row in (srv.get("/api/cases/known?suspects=1", timeout=60.0).get("cases") or [])[:6]:
            cid = row.get("case_id") or row.get("id")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            cf = srv.get(f"/api/cases/{cid}/file", timeout=60.0)
            cb["checked_cases"] += 1
            t_key = f_key = ""
            for it in cf.get("items") or []:
                kk, key = str(it.get("kind") or it.get("k") or ""), str(it.get("key") or "")
                if kk:
                    kinds.add(kk)
                if kk == "suspect" and not (it.get("c") or it.get("who")):
                    cb["blank_suspect_cards"] += 1
                t_key = t_key or (key if key.startswith("t") else "")
                f_key = f_key or (key if key.startswith("f") else "")
            if t_key and f_key and cb["links_tried"] < 2:
                try:
                    srv.post(f"/api/cases/{cid}/board", {"op": "link", "a": t_key, "b": f_key, "rel": "c"}, timeout=30.0)
                    cb["links_tried"] += 1
                except Exception as exc:
                    cb["errors"].append(str(exc)[:160])
    except Exception:
        pass


def run_scenario30(backend_dir: str, src_world: str, work_dir: str, *,
                   days: int = 30, no_llm: bool = False, port: Optional[int] = None) -> Dict[str, Any]:
    """Run 30-day scripted HTTP scenario exercising all 5 epic pillars."""
    wdir = sh.copy_world(src_world, os.path.join(work_dir, "scenario30"))
    pre = _preboot_snapshot(wdir)
    pillars: Dict[str, Any] = {
        "travel_preview": {}, "calendar_start": {}, "calendar_end": {},
        "case_board": {"checked_cases": 0, "blank_suspect_cards": 0, "links_tried": 0, "clue_kinds": [], "errors": []},
        "player_murder": {"attempted": False, "coverup_attempted": False}, "moot_thin_proof": {"checked": False},
    }
    seen_cases, clue_kinds, murder_day, coverup_done, moot_done = set(), set(), 0, False, False

    with sh.ScenarioServer(backend_dir, wdir, port=port, probe=True, no_llm=no_llm) as srv:
        if not no_llm:
            srv.wait_llama(timeout_s=300.0)
        srv.room()
        if pre["travel_dest_id"]:
            try:
                pv = srv.post("/api/travel/plan/preview", {"target_id": pre["travel_dest_id"], "mode": "horse"}, timeout=60.0)
                pillars["travel_preview"] = {"ok": True, "trivial": bool(pv.get("trivial")), "target": (pv.get("target") or {}).get("name", "")}
            except Exception as exc:
                pillars["travel_preview"] = {"ok": False, "error": str(exc)[:200]}
        pillars["calendar_start"] = _check_church_calendar(srv)
        for day in range(1, max(1, int(days)) + 1):
            srv.tick(minutes=240, skip_idle=True)
            _poll_cases_and_board(srv, seen_cases, clue_kinds, pillars["case_board"])
            if not murder_day and day == min(10, max(2, days // 3)) and pre["keep_targets"]:
                tgt = pre["keep_targets"][0]
                try:
                    srv.get(f"/api/dev/bring/{tgt['cid']}", timeout=120.0)
                    mr, wd = srv.post("/api/crime/murder", {"target_id": tgt["cid"]}, timeout=120.0), srv.get("/api/wardrobe", timeout=60.0)
                    pillars["player_murder"].update(attempted=True, target=tgt["name"], noble_or_council=tgt["is_noble"] or tgt["councillor"],
                                                    ok=bool(mr.get("ok")), alive=bool(mr.get("alive")),
                                                    wardrobe_keys=sorted(wd)[:6] if isinstance(wd, dict) else [])
                except Exception as exc:
                    pillars["player_murder"].update(attempted=True, error=str(exc)[:200])
                murder_day = day
            elif murder_day and not coverup_done and day >= murder_day + 1:
                try:
                    for m in ((srv.get("/api/matters", timeout=60.0) or {}).get("matters") or []):
                        dec = next((v for v in (m.get("verbs") or []) if v.get("id") == "decree"), None)
                        ch = next((c for c in ((dec or {}).get("choices") or [])
                                   if c.get("id") == "close_inquiry" and c.get("enabled", True)), None)
                        if ch:
                            res = srv.post("/api/matters/act", {"matter_id": m.get("id") or "", "verb": "decree", "args": {"choice": "close_inquiry"}}, timeout=60.0)
                            pillars["player_murder"].update(coverup_attempted=True, coverup_verb="decree:close_inquiry", coverup_ok=bool(res.get("ok")))
                            coverup_done = True
                            break
                        if m.get("kind") == "inquiry" and str(m.get("id") or "").startswith("case:"):
                            res = srv.post("/api/justice/withdraw", {"case_id": str(m["id"])[5:]}, timeout=60.0)
                            pillars["player_murder"].update(coverup_attempted=True, coverup_verb="justice_withdraw", coverup_ok=bool(res.get("ok")))
                            coverup_done = True
                            break
                except Exception:
                    pass
            if not moot_done and day >= min(14, max(3, days // 2)):
                try:
                    jc, ms = srv.get("/api/justice/cases", timeout=60.0), srv.get("/api/moot/state", timeout=60.0)
                    pillars["moot_thin_proof"] = {"checked": True, "justice_case_count": len(jc.get("cases") or []) if isinstance(jc, dict) else 0,
                                                  "moot_open": bool(isinstance(ms, dict) and ms.get("open")),
                                                  "thin_proof_seen": "thin_proof" in json.dumps(ms, default=str)}
                    moot_done = True
                except Exception:
                    pass
            _sleep_night(srv)
        pillars["calendar_end"] = _check_church_calendar(srv)
        pillars["case_board"]["clue_kinds"] = sorted(clue_kinds)
        log_text = srv.log_text()

    lm, dm = _parse_backend_log(log_text, []), _audit_world_db(wdir, pre["start_min"], pre["start_day_ord"])
    checks = {"travel_preview_from_keep": bool(pillars["travel_preview"].get("ok")),
              "zero_blank_suspect_cards": pillars["case_board"]["blank_suspect_cards"] == 0,
              "church_calendar_town_names": not pillars["calendar_end"].get("missing_town_name"),
              "zero_tracebacks": lm["tracebacks"] == 0 and lm["unbound_local"] == 0,
              "damage_scan_clean": dm["damage_scan"].get("kind") == "clean"}
    return {"mode": "scenario30", "days": days, "pillars": pillars, "log": lm, "db": dm, "checks": checks}


def _print_summary(report: Dict[str, Any]) -> None:
    lm, dm = report["log"], report["db"]
    print(f"\n=== {report['mode'].upper()} SUMMARY ===", flush=True)
    print(f"  decisions={lm['decision_count']} drama={lm['drama_decision_count']} "
          f"tracebacks={lm['tracebacks']} 500s={lm['server_500s']} intents={lm['intent_counts']}", flush=True)
    print(f"  new_deeds={dm['deeds_new']} | privacy(new)={dm['affair_privacy_new']} all={dm['affair_privacy_all']}", flush=True)
    print(f"  cases new={len(dm['cases_new'])} non_theft={len(dm['non_theft_cases_new'])} "
          f"found_slain={len(dm['found_slain_cases'])} shire={len(dm['shire_cases'])} "
          f"thin_proof_dooms={dm['thin_proof_judgements']} holy_wars_d1_7={dm['holy_wars_d1_7']}", flush=True)
    print(f"  damage_scan={dm['damage_scan']}", flush=True)
    for k, ok in report["checks"].items():
        print(f"  {'PASS' if ok else 'FAIL'} {k}", flush=True)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Live emergent-drama soak & 30-day Crime Depth scenario.")
    for flags, kw in (
        (("--mode",), dict(choices=("pulse", "scenario30", "both"), default="pulse")),
        (("--world",), dict(default="", help="World name under main backend/worlds/ or path.")),
        (("--days",), dict(type=int, default=3, help="Waking days for --mode pulse (default 3).")),
        (("--pulses-per-day",), dict(type=int, default=24, help="Pulses per waking day (default 24).")),
        (("--gap-s",), dict(type=float, default=5.2, help="Seconds between pulses (default 5.2).")),
        (("--tick-min",), dict(type=int, default=15, help="Game minutes per daytime tick (default 15).")),
        (("--tick-every",), dict(type=int, default=2, help="Tick every N pulses (default 2).")),
        (("--scenario-days",), dict(type=int, default=30, help="Days for --mode scenario30 (default 30).")),
        (("--no-llm",), dict(action="store_true", help="Allow --mode scenario30 without llama-server.")),
        (("--port",), dict(type=int, default=None, help="Explicit ephemeral port (NEVER 8000).")),
        (("--report",), dict(default="", help="Optional JSON report output path.")),
        (("--keep-temp",), dict(action="store_true", help="Keep temporary world copies after exit.")),
    ):
        ap.add_argument(*flags, **kw)
    return ap.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if args.port == 8000:
        raise SystemExit("ERROR: Port 8000 is reserved for the live game and must never be used.")
    if _listening(8000):
        print("SKIP: :8000 is listening (live game may be running); refusing to run.", flush=True)
        return 0
    src_world, work_dir, reports = _resolve_source_world(args.world, _BACKEND), _make_work_dir(), []
    print(f"[soak] mode={args.mode} src={src_world} work={work_dir}", flush=True)
    try:
        if args.mode in ("pulse", "both"):
            reports.append(run_pulse_soak(_BACKEND, src_world, work_dir, days=args.days, pulses_per_day=args.pulses_per_day,
                                          gap_s=args.gap_s, tick_min=args.tick_min, tick_every=args.tick_every, port=args.port))
            _print_summary(reports[-1])
        if args.mode in ("scenario30", "both"):
            reports.append(run_scenario30(_BACKEND, src_world, work_dir, days=args.scenario_days, no_llm=args.no_llm, port=args.port))
            _print_summary(reports[-1])
        if args.report:
            with open(os.path.abspath(args.report), "w", encoding="utf-8") as fh:
                json.dump({"source_world": src_world, "reports": reports}, fh, indent=2, default=str)
    finally:
        if args.keep_temp:
            print(f"[soak] --keep-temp set; scratch retained at {work_dir}", flush=True)
        else:
            shutil.rmtree(work_dir, ignore_errors=True)
            print(f"[soak] cleaned scratch {work_dir}", flush=True)
    failed = [f"{r['mode']}:{k}" for r in reports for k, ok in r["checks"].items() if not ok]
    if failed:
        print(f"[soak] FAILED checks: {', '.join(failed)}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
