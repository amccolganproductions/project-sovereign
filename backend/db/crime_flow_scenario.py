"""Headless HTTP scenario - the crime-flow epic END TO END (PLAN.md section 2 / R9).

"END-TO-END OR IT DID NOT HAPPEN": the 11-23 / 11-26 epics were green on probes that
built cases directly, and nothing walked a crime the way the player does. This walks it.

Two FRESH worlds are forged the way a new game forges them (population_engine --params,
the wizard's own params shape): the player a COUNT, and the player a DUKE (the title
split: works and county blobs live on the seat's COUNT title, the moot on HIS seat).
Each is cached per engine revision (git HEAD) under the probe work dir, and every run
boots real uvicorn on a fresh COPY of the cache. The model is a scripted OpenAI-
compatible stub (db/llm_stub.py) reached through SOVEREIGN_LLM_BASE_URL, so the run
never touches the user's llama-server on :8080.

THE WALK (each step an assert; a table at the end):
  a  Day 1 14:00: the opening matter is a WORK (opening:works) or the raise-coin card;
     no crime card; the lord knows no deed of the opening crime; the council sits TODAY.
     Table it, pass to the sitting, convene, carry it by decree, the work is begun.
  b  Days 2-3: pulses and ticks; by Day 3 the crime is BROUGHT (the lord holds the deed,
     the card leads with Open a case / Let it lie / Keep it quiet); nothing before Day 3.
  c  Open a case: ONE case on the deed, the same id on /api/matters, /api/deed/{id},
     /api/cases/known, /api/parley/matters and the council state when tabled.
  d  A talk with someone in the case: /api/cases/askable lists it; ask_matter -> the
     stub's `testify` -> a testified record in /api/cases/{id}/file.
  e  Send someone to inquire (officer elsewhere in the keep): by_page, the page arrives,
     the mission runs, its report reaches the lord.
  f  Table the case; at the sitting the chamber shows its courses; carry "charge" by
     decree -> accused, on HIS moot.
  g  Friday: the moot; convene; proceed; a doom -> a judgement deed, the case settled.
  h  GET /api/parley/deeds and /api/matters each under 1.5 s.
  i  A second boot with SOVEREIGN_SYNC_DAY_PASSES=0 for a-b (the strike_opening race).

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\crime_flow_scenario.py [--keep]
        [--reforge] [--only count|duke] [--forge-only] [--skip-async]
        [--kind chest_short|strongbox_forced|chamber_theft]   (forces the forge's opening
        whodunnit through SOVEREIGN_OPENING_KIND, read by opening_hook.plan; probe-only)

States are asserted, never words. It cannot judge prose or the look: the user still plays.
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import scenario_harness as sh  # noqa: E402

RANKS = {"count": 7311, "duke": 7312}      # forge seed per rank
STALL_S = 1.5                               # an in-play stall is a bug (user rule)


# --------------------------------------------------------------------------- forging

def _work_base() -> str:
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or os.path.join(
        tempfile.gettempdir(), "sovereign_crime_flow")
    os.makedirs(base, exist_ok=True)
    return base


def _engine_rev() -> str:
    """HEAD plus a hash of the uncommitted backend diff: a builder's edit to the forge re-forges."""
    import hashlib
    try:
        head = subprocess.check_output(["git", "rev-parse", "--short=10", "HEAD"], cwd=_BACKEND,
                                       text=True, stderr=subprocess.DEVNULL).strip()
        diff = subprocess.check_output(["git", "diff", "HEAD", "--", "db",
                                        ":!db/crime_flow_scenario.py", ":!db/llm_stub.py", ":!db/*_probe.py"], cwd=_BACKEND,
                                       stderr=subprocess.DEVNULL)
        return head + ("" if not diff.strip() else "-" + hashlib.sha1(diff).hexdigest()[:8])
    except Exception:
        return "norev"


def forge(rank: str, reforge: bool = False) -> str:
    """The cached forged world dir for `rank` (count|duke), forging it when absent."""
    kind = os.environ.get("SOVEREIGN_OPENING_KIND") or ""      # --kind: its own cached forge
    cache = os.path.join(_work_base(), "cache", _engine_rev(), rank + (f"-{kind}" if kind else ""))
    done = os.path.join(cache, "_forged.ok")
    if os.path.exists(done) and not reforge:
        return cache
    shutil.rmtree(cache, ignore_errors=True)
    os.makedirs(os.path.join(cache, "gen"), exist_ok=True)
    params = os.path.join(cache, "params.json")
    with open(params, "w", encoding="utf-8") as f:
        json.dump({"world_name": f"CrimeFlow{rank.title()}", "seed": RANKS[rank],
                   "map": {"num_counties": 20, "num_duchies": 2, "num_kingdoms": 1},
                   "player": {"first_name": "Aldric", "gender": "Male", "age": 30,
                              "ruler_tier": rank.title(), "capital_name": "Larkhold"},
                   "enrich": False, "portraits": False}, f)
    env = dict(os.environ)
    env.update({"SOVEREIGN_WORLD_DIR": cache, "SOVEREIGN_NO_LLM": "1",
                "PYTHONIOENCODING": "utf-8"})
    t0 = time.monotonic()
    print(f"[forge] {rank}: forging into {cache} ...", flush=True)
    with open(os.path.join(cache, "forge.log"), "w", encoding="utf-8") as lf:
        rc = subprocess.call([sh.find_venv_python(_BACKEND), "-u", "-m", "db.population_engine",
                              "--params", params], cwd=_BACKEND, env=env, stdout=lf,
                             stderr=subprocess.STDOUT, timeout=1200)
    if rc != 0 or not os.path.exists(os.path.join(cache, "world.kuzu")):
        raise RuntimeError(f"forge {rank} failed rc={rc}; see {cache}\\forge.log")
    open(done, "w").close()
    print(f"[forge] {rank}: done in {time.monotonic() - t0:.0f}s", flush=True)
    return cache




# --------------------------------------------------------------------------- the table

STEPS: List[Tuple[str, str, str, str]] = []      # (world, step, PASS|FAIL|SKIP, evidence)
_WORLD = [""]


def check(step: str, cond: bool, evidence: Any = "") -> bool:
    st = "PASS" if cond else "FAIL"
    ev = evidence if isinstance(evidence, str) else json.dumps(evidence, default=str)
    STEPS.append((_WORLD[0], step, st, "" if cond else ev[:900]))
    print(f"[{_WORLD[0]}] {st} {step}" + ("" if cond else f"  <- {ev[:900]}"), flush=True)
    return cond


def skip(step: str, why: str) -> None:
    STEPS.append((_WORLD[0], step, "SKIP", why[:300]))
    print(f"[{_WORLD[0]}] SKIP {step}  ({why[:300]})", flush=True)


def _try(fn, *a, **kw):
    """(result, None) or (None, the error text with its response body)."""
    try:
        return fn(*a, **kw), None
    except Exception as exc:
        return None, str(exc)[:900]


def _case_state(f) -> Optional[str]:
    """The case's state on /api/cases/{id}/file (cases_api.case_file: under `case`)."""
    return ((f or {}).get("case") or {}).get("state")


def _js(x) -> str:
    return json.dumps(x, default=str)


def _quote(x: str) -> str:
    import urllib.parse
    return urllib.parse.quote(x)


# --------------------------------------------------------------------------- reading the forge

def _read_world(world_dir: str) -> Dict[str, Any]:
    """Before boot (the server holds the lock after): the lord, his seat county blob's opening
    crime (issue_kind / issue_deed_ids - whatever kind was dealt), and his council's names."""
    import kuzu
    db = kuzu.Database(os.path.join(world_dir, "world.kuzu"), read_only=True)
    c = kuzu.Connection(db)

    def rows(q, p=None):
        r = c.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out
    try:
        pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
        info: Dict[str, Any] = {"pid": pid, "issue_kind": None, "deed_ids": [], "county_id": None}
        for lid, blob in rows("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(:TitleNode)-[:CAPITAL_LOCATION]->"
                              "(l:LocationNode) RETURN l.id, l.blob", {"p": pid}):
            b = json.loads(blob or "{}") or {}
            if b.get("issue_kind") or b.get("issue_deed_ids"):
                # FR1: the forge only DEALS an opening crime (made at the dawn of Day 2); the
                # deed it will be made under rides `issue_make.deed_id` until then
                mk = b.get("issue_make") if isinstance(b.get("issue_make"), dict) else {}
                info.update(county_id=lid, issue_kind=b.get("issue_kind"),
                            deed_ids=list(b.get("issue_deed_ids") or [])
                            or ([mk["deed_id"]] if mk.get("deed_id") else []),
                            issue_title=b.get("issue_title"))
                break
        info["titles"] = [r[0] for r in rows("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                                             "RETURN t.id", {"p": pid})]
        # justice_engine._is_noble: blood or a held title. A noble charged is BOUND OVER to the
        # shire (court_for), never heard at his moot - steps f/g walk the moot, so they charge a
        # commoner when one is offered (12-02: a re-forged Duke world's first suspect was a lady)
        info["nobles"] = ({r[0] for r in rows("MATCH (c:Character) WHERE coalesce(c.is_noble, false) "
                                              "RETURN c.id")}
                          | {r[0] for r in rows("MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                                                "RETURN DISTINCT c.id")})
        info["council"] = {r[0]: (r[1], list(r[2] or [])) for r in rows(
            "MATCH (c:Character) WHERE c.council_of = $p RETURN c.id, c.name, c.roles", {"p": pid})}
        return info
    finally:
        c.close()
        db.close()


# --------------------------------------------------------------------------- the clock

def _now(s) -> datetime.datetime:
    h = s.get("/api/player/hud")
    return datetime.datetime.strptime(f"{h['date']} {h['time']}", "%d %b, %Y %I:%M %p")


def _at(d: datetime.date, hh: int, mm: int = 0) -> datetime.datetime:
    return datetime.datetime(d.year, d.month, d.day, hh, mm)


def _walk_in(s) -> Optional[str]:
    """What the client does after a pulse: read the room; a walk-up arriving (entry_event
    approach) opens the talk on the bearer, her first line is asked (the stub answers) and SHOWN
    (opener_shown), as openerInActiveParley does. Returns the bearer's cid or None."""
    ev = (s.get("/api/room") or {}).get("entry_event") or {}
    if ev.get("kind") != "approach" or not ev.get("npc_id"):
        return None
    who = ev["npc_id"]
    # FR5: a thin (placeholder) bearer is written by the model on contact in play; this run has
    # no model (SOVEREIGN_NO_LLM), so the probe-only stand-in writes her before her first word
    _try(s.get, f"/api/dev/fit_to_speak/{who}")
    for _ in range(3):
        r, err = _try(s.post, "/api/parley/interject",
                      {"deliberate": False, "auto": False, "opener": who, "defer_word": True}, timeout=120.0)
        if r and r.get("spoke"):
            break
        if not r or not r.get("retryable"):
            break
        time.sleep(2.0)
    shown, serr = _try(s.post, "/api/parley/opener_shown", {"cid": who})
    if os.environ.get("CF_DEBUG"):
        print(f"  [walk-in] {who[:8]} interject={_js(r or err)[:400]} shown={_js(shown or serr)[:200]}", flush=True)
    return who


def advance(s, until: datetime.datetime, step_min: int = 30, pulse: bool = True, on_step=None,
            stop=None) -> datetime.datetime:
    """Spend the lord's time to `until` in ticks (the world clock is his alone), a pulse after each
    (the feet, the walk-ups), on_step reading the room as the client does. stop(now) ends early."""
    now = _now(s)
    guard = 0
    while now < until and guard < 3000:
        guard += 1
        if now.hour >= 21 and until >= _at(now.date() + datetime.timedelta(days=1), 8, 0):
            # the lord goes to bed, as the player does: a night is slept (end-scene wakes him
            # at 08:00), never ticked awake through the small hours
            _try(s.post, "/api/parley/leave", {})
            r, err = _try(s.post, "/api/end-scene", {}, timeout=600.0)
            if err:
                print(f"  [sleep] {now}: {err[:300]}", flush=True)
            else:
                if on_step:
                    on_step(s)
                now = _now(s)
                continue
        mins = int(min(step_min, max(1, (until - now).total_seconds() // 60)))
        r, err = _try(s.tick, mins)
        if err:
            print(f"  [tick] {now}: {err[:300]}", flush=True)
            _try(s.post, "/api/parley/leave", {})
            r, err = _try(s.tick, mins)
            if err:
                raise RuntimeError(f"the clock would not move at {now}: {err}")
        if pulse:
            _try(s.post, "/api/idle/pulse", {}, timeout=120.0)
        if on_step:
            on_step(s)
        new = _now(s)
        if new <= now:
            print(f"  [tick] the clock stood at {now}; {_js(r)[:200]}", flush=True)
            _try(s.post, "/api/parley/leave", {})
        now = new
        if stop and stop(now):
            break
    return now


# --------------------------------------------------------------------------- the walk

class Ctx:
    def __init__(self, s, info, stub):
        self.s, self.info, self.stub = s, info, stub
        self.timing: Dict[str, float] = {}
        self.rooms: Dict[str, str] = {}
        self.hall: Optional[str] = None
        self.deed = (info.get("deed_ids") or [None])[0]
        self.case_id: Optional[str] = None
        self.case_card: Optional[Dict[str, Any]] = None
        self.bearer: Optional[str] = None
        self.suspect: Optional[str] = None
        self.charged: Optional[str] = None     # FR10: whom the decree really charged (g7 reads his dossier)
        self.officers_sent: List[str] = []

    def timed_get(self, path: str):
        t0 = time.monotonic()
        r, err = _try(self.s.get, path, timeout=60.0)
        dt = time.monotonic() - t0
        key = path.split("?")[0]
        self.timing[key] = max(self.timing.get(key, 0.0), dt)
        return r, err

    def knows_deed(self) -> bool:
        if not self.deed:
            return False
        # FR5: the forge DEALS a kind, but the night may make another (opening_crimes: an empty
        # chest falls back to a forced strongbox). Every opening deed of this lord carries the same
        # suffix (deed_opening_<kind>_<_h(pid)>): whichever he comes to hold is the crime walked.
        pre, _, suf = self.deed.rpartition("_")
        cands = [self.deed] + ([f"deed_opening_{k}_{suf}" for k in ("chest", "strongbox", "chamber")
                                if f"deed_opening_{k}_{suf}" != self.deed]
                               if pre.startswith("deed_opening_") else [])
        for did in cands:
            r, err = _try(self.s.get, f"/api/deed/{did}")
            if r and not err:
                self.deed = did
                return True
        return False

    def room_of(self, cid: str) -> Optional[str]:
        name = (self.info["council"].get(cid) or ("",))[0]
        if not name:    # FR10: /api/dev/who matches by NAME only; a servant suspect is no councillor
            dos, _ = _try(self.s.get, f"/api/character/{cid}/dossier")
            name = str((dos or {}).get("name") or "")
        r, _ = _try(self.s.get, "/api/dev/who?q=" + _quote(name or cid))
        for soul in (r or {}).get("souls") or []:
            if soul.get("cid") == cid:
                return soul.get("room")
        return None

    def to_hall(self):
        if self.hall:
            self.s.get(f"/api/dev/teleport/{self.hall}")


def _enter_keep(cx: Ctx) -> None:
    """What the client does on arrival: the keep is entered (/api/world/poi then each building,
    which builds the interior and homes the household), and the lord stands in his great hall
    (the dev teleport stands in for the client placing him in the room he enters)."""
    s = cx.s
    fort = (s.get("/api/room") or {}).get("player_room")
    poi = s.get(f"/api/world/poi/{fort}", timeout=300)
    for st in poi.get("structures") or []:
        b = s.get(f"/api/world/building/{st['id']}", timeout=300)
        for r in b.get("rooms") or []:
            cx.rooms[r.get("id")] = r.get("name") or ""
    cx.hall = next((k for k, v in cx.rooms.items() if v == "Great Hall"), None)
    cx.to_hall()
    s.post("/api/dev/valet/intro", {"done": True, "sweep": True})


def _sit(cx: Ctx, matter_id: str, when: datetime.datetime) -> Optional[Dict[str, Any]]:
    """Walk (teleport) to the council hall for the sitting `when`, wait for the table, convene,
    put `matter_id`. -> the convene payload, or None (with its failure recorded by the caller)."""
    s = cx.s
    advance(s, when - datetime.timedelta(minutes=10), step_min=30)
    c = (s.get("/api/room") or {}).get("council") or {}
    if not c.get("room_id"):
        return {"_error": f"no sitting is called: {c}"}
    s.get(f"/api/dev/teleport/{c['room_id']}")
    advance(s, when + datetime.timedelta(minutes=5), step_min=5)
    for _ in range(6):
        c = (s.get("/api/room") or {}).get("council") or {}
        if c.get("open") and int(c.get("at_board") or 0) >= 2:
            break
        s.pulse(1)
    conv, err = _try(s.post, "/api/council/convene", {}, timeout=180)
    for _ in range(6):      # FR12 run 1: 'gathering' - the chair not yet in his seat; give him a few minutes
        if not (conv and conv.get("gathering") and not conv.get("convened")):
            break
        s.pulse(1)
        conv, err = _try(s.post, "/api/council/convene", {}, timeout=180)
    if not conv:
        return {"_error": err}
    return conv


def step_a(cx: Ctx) -> Optional[Dict[str, Any]]:
    s = cx.s
    _enter_keep(cx)
    s.pulse(2)
    now = _now(s)
    check("a0 the game opens on Day 1 at 14:00", now.date() == datetime.date(1066, 1, 1)
          and now.hour == 14, str(now))
    m, err = cx.timed_get("/api/matters")
    m = m or {}
    mats = m.get("matters") or []
    works = next((x for x in mats if (x.get("ref") or {}).get("opening_hook")
                  and (x.get("ref") or {}).get("opening_kind") in ("works", "raise_coin")), None)
    check("a1 the opening matter is a WORK (opening:works) or the raise-coin card",
          works is not None, [x.get("id") for x in mats] or err)
    crimeish = [x.get("id") for x in mats if x.get("kind") in ("reported_deed", "hall_case")
                or (cx.deed and cx.deed in _js(x)) or "skim" in str(x.get("id"))]
    check("a2 no crime card on Day 1", not crimeish, crimeish)
    check("a3 the lord holds no KNOWS_DEED on the opening crime deed",
          bool(cx.deed) and not cx.knows_deed(),
          f"deed={cx.deed} kind={cx.info.get('issue_kind')}")
    today = now.date().toordinal()
    cinfo = m.get("council") or {}
    check("a4 council_info says the council sits TODAY (on arrival, before his time is spent)",
          cinfo.get("next_day") == today, cinfo)
    if not works:
        return None
    r, err = _try(s.post, "/api/matters/act", {"matter_id": works["id"], "verb": "table"})
    # FR1: the Day-1 sitting is minted on arrival with the works baked on it, so the card already
    # reads tabled (matters' own "already on the agenda") - tabled either way
    check("a5 the works card is tabled ('Put to the council')",
          bool(r and (r.get("ok") or "already on the agenda" in str(r.get("reason") or ""))), r or err)
    advance(s, _at(now.date(), 14, 30), step_min=15)
    cinfo2 = (s.get("/api/matters") or {}).get("council") or {}
    c = (s.get("/api/room") or {}).get("council") or {}
    check("a6 the sitting is called for TODAY (council_info and the room agree)",
          cinfo2.get("next_day") == today and int(c.get("opens_abs") or 0) // 1440 == today,
          {"council_info": cinfo2, "room.council": c})
    at = (int(c.get("opens_abs") or 0) % 1440) if c.get("opens_abs") else 15 * 60
    conv = _sit(cx, works["id"], _at(now.date(), at // 60, at % 60))
    check("a7 the council convenes with the lord in the chamber", bool(conv and conv.get("convened")), conv)
    if not (conv and conv.get("convened")):
        return works
    prop, err = _try(s.post, "/api/council/propose", {"matter_id": works["id"]}, timeout=180)
    check("a8 the works is put to the table", bool(prop and prop.get("phase")), prop or err)
    spec = None
    if works.get("kind") != "steward_ask":
        st = s.get("/api/council/state") or {}
        ch = st.get("matter_choices") or []
        spec = (ch[0] or {}).get("spec") if ch else None
    body: Dict[str, Any] = {"carry": True}
    if spec:
        body.update(spec=spec, matter_id=works["id"])
    dec, err = _try(s.post, "/api/council/decree", body, timeout=180)
    applied = (dec or {}).get("applied") or {}
    check("a9 carried by decree, and the motion is APPLIED",
          bool(dec and dec.get("carried") and applied.get("ok")), dec or err)
    _try(s.post, "/api/council/adjourn", {}, timeout=180)
    eco, err = _try(s.get, "/api/finance/economy")
    args = (works.get("motion") or {}).get("args") or {}
    active = []
    for t in (eco or {}).get("titles") or []:
        for cty in ((t.get("works") or {}).get("counties") or []):
            if cty.get("active"):
                active.append({"title": t.get("id"), "county": cty.get("county_id"), "active": cty.get("active")})
    if works.get("kind") == "steward_ask":
        check("a10 the Works tab shows the work begun",
              any(str(args.get("key") or "?") in _js(a["active"]) for a in active), active or err)
    else:
        check("a10 the lever carried is applied", bool(applied.get("ok")), dec)
    cx.to_hall()
    return works


def step_b(cx: Ctx) -> bool:
    """Days 2-3: nothing before Day 3; on Day 3 the crime is BROUGHT."""
    s = cx.s
    d1 = datetime.date(1066, 1, 1)
    seen: Dict[str, Any] = {"bearers": []}

    def watch(srv):
        who = _walk_in(srv)
        known = cx.knows_deed()
        if who:
            seen["bearers"].append((str(_now(srv)), who, known))
            if known and "bearer" not in seen:
                seen["bearer"] = who
            _try(srv.post, "/api/parley/leave", {})
        if known and "known_at" not in seen:
            seen["known_at"] = _now(srv)
    cx.to_hall()
    advance(s, _at(d1 + datetime.timedelta(days=1), 7, 0), step_min=120, on_step=watch)
    advance(s, _at(d1 + datetime.timedelta(days=2), 6, 0), step_min=30, on_step=watch,
            stop=lambda n: "known_at" in seen)
    early = seen.get("known_at")
    check("b1 nothing about the crime before Day 3 (no KNOWS_DEED on Days 1-2)", not early,
          {"known_at": str(early), "bearers": seen["bearers"]})
    if not cx.deed:
        check("b2 an opening crime was dealt at the forge", False,
              f"issue_kind={cx.info.get('issue_kind')} deed_ids={cx.info.get('deed_ids')}")
        return False
    advance(s, _at(d1 + datetime.timedelta(days=2), 20, 0), step_min=20, on_step=watch,
            stop=lambda n: "known_at" in seen)
    ka = seen.get("known_at")
    check(f"b2 on Day 3 the crime ({cx.info.get('issue_kind')}) is BROUGHT: the lord holds the deed",
          bool(ka) and ka.date() == d1 + datetime.timedelta(days=2),
          {"known_at": str(ka), "walk_ups": seen["bearers"]})
    cx.bearer = seen.get("bearer")
    check("b3 ...brought in person (the walk-up that told it)", bool(cx.bearer), seen["bearers"])
    m, _ = cx.timed_get("/api/matters")
    card = next((x for x in (m or {}).get("matters") or [] if cx.deed in _js(x)), None)
    verbs = [v.get("id") for v in (card or {}).get("verbs") or []]
    cx.case_card = card
    check("b4 the card leads with Open a case / Let it lie / Keep it quiet",
          bool(card) and verbs[:1] == ["open_case"] and "let_lie" in verbs and "keep_quiet" in verbs,
          {"card": (card or {}).get("id"), "kind": (card or {}).get("kind"), "verbs": verbs,
           "ids": [x.get("id") for x in (m or {}).get("matters") or []]})
    return bool(ka) or bool(card)


def step_c(cx: Ctx) -> bool:
    s = cx.s
    card = cx.case_card
    if card and "open_case" in _js(card.get("verbs")):
        r, err = _try(s.post, "/api/matters/act", {"matter_id": card["id"], "verb": "open_case"})
    else:
        r, err = _try(s.post, "/api/cases/open", {"deed_id": cx.deed})
    check("c1 Open a case answers ok", bool(r and r.get("ok")), r or err)
    kc, _ = _try(s.get, "/api/cases/known")
    rows = [k for k in (kc or {}).get("cases") or [] if k.get("deed_id") == cx.deed]
    check("c2 ONE case on the deed (/api/cases/known)", len(rows) == 1, (kc or {}).get("cases"))
    if not rows:
        return False
    cx.case_id = rows[0]["case_id"]
    m, _ = cx.timed_get("/api/matters")
    check("c3 the same case id on /api/matters", cx.case_id in _js(m), [x.get("id") for x in (m or {}).get("matters") or []])
    d, err = _try(s.get, f"/api/deed/{cx.deed}")
    check("c4 the same case id on /api/deed/{id}", cx.case_id in _js(d), err or _js(d)[:400])
    r2, err = _try(s.post, "/api/matters/act", {"matter_id": (card or {}).get("id", ""), "verb": "open_case"})
    kc2, _ = _try(s.get, "/api/cases/known")
    n2 = len([k for k in (kc2 or {}).get("cases") or [] if k.get("deed_id") == cx.deed])
    check("c5 Open a case twice still makes ONE case", n2 == 1, {"second": r2 or err, "n": n2})
    f, err = _try(s.get, f"/api/cases/{cx.case_id}/file")
    sus = [x.get("cid") or x.get("id") for x in (f or {}).get("suspects") or []]
    cx.suspect = next((c for c in sus if c), None)
    print(f"  [case] {cx.case_id} state={_case_state(f)} suspects={sus}", flush=True)
    return True


def step_d(cx: Ctx) -> bool:
    """A talk with a person in the case; ask_matter on a topic; a testified record lands."""
    s = cx.s
    ask, err = _try(s.get, "/api/cases/askable")
    check("d1 /api/cases/askable lists the case", cx.case_id in _js(ask), err or _js(ask)[:400])
    who = cx.suspect or cx.bearer
    if not who:
        check("d2 someone in the case to question", False, "no suspect and no bearer")
        return False
    room = cx.room_of(who)
    if room:
        s.get(f"/api/dev/teleport/{room}")       # the lord walks to them (the walk stood in)
    _try(s.get, f"/api/dev/fit_to_speak/{who}")     # the model's on-contact sheet, stood in (no model here)
    r, err = _try(s.post, "/api/parley/initiate", {"npc_id": who, "type": "casual", "opener": ""}, timeout=120)
    if not (r and (r.get("accepted") or r.get("ok") or r.get("members"))):
        print(f"  [talk] initiate: {r or err}", flush=True)
    pm, perr = _try(s.get, "/api/parley/matters")
    check("d2 the case rides the talk's matters (/api/parley/matters, docked)", cx.case_id in _js(pm),
          perr or _js(pm)[:500])
    tp, err = _try(s.get, f"/api/cases/{cx.case_id}/topics")
    topics = [t.get("id") for t in (tp or {}).get("topics") or [] if t.get("id") and t.get("id") != "general"]
    check("d3 the case offers topics to ask about", bool(topics), tp or err)
    f0, _ = _try(s.get, f"/api/cases/{cx.case_id}/file")
    n0 = _js(f0).count("testif")
    calls0 = len(cx.stub.testified())
    ch, err = _try(s.post, "/api/chat", {"message": "", "to_npc": who, "tokens": [
        {"verb": "ask_matter", "case_id": cx.case_id, "topic": (topics or ["general"])[0]}]}, timeout=180)
    offered = cx.stub.testified()[calls0:]
    check("d4 the turn's grammar offered testimony (the stub chose a `testify` id)", bool(offered),
          {"chat": (ch or err) if not isinstance(ch, dict) else {k: ch.get(k) for k in ("ask_matter", "speech", "refused", "error")},
           "calls": len(cx.stub.calls)})
    f1, err = _try(s.get, f"/api/cases/{cx.case_id}/file")
    check("d5 a testified record appears in /api/cases/{id}/file", _js(f1).count("testif") > n0,
          err or {"before": n0, "testimony": (f1 or {}).get("testimony")})
    _try(s.post, "/api/parley/leave", {})
    cx.to_hall()
    return True


def step_e(cx: Ctx) -> bool:
    """Send someone to inquire: an officer elsewhere in the keep gets it by the page."""
    s = cx.s
    cx.to_hall()
    inv, err = _try(s.get, f"/api/cases/{cx.case_id}/investigators")
    cands = [(x.get("cid") or x.get("id"), x) for x in (inv or {}).get("investigators") or (inv or {}).get("people") or []]
    cands = [c for c in cands if c[0] and c[0] not in (cx.suspect, cx.info["pid"])]
    check("d6 the investigators list leaves the accused out", cx.suspect is None
          # FR10: by the rows' cids - a skim's case id embeds the steward's cid (deed_opening_skim_<cid>)
          or cx.suspect not in [str(x.get("cid") or x.get("id") or "") for x in
                                (inv or {}).get("investigators") or (inv or {}).get("people") or []],
          _js(inv)[:400] if inv else err)
    off = None
    for cid, row in cands:
        rm = cx.room_of(cid)
        if rm and rm != cx.hall:
            off = cid
            break
    if not off:
        check("e1 an officer elsewhere in the keep to send", False, {"candidates": [c[0] for c in cands], "err": err})
        return False
    cx.officers_sent.append(off)
    r, err = _try(s.post, "/api/cases/inquire", {"case_id": cx.case_id, "officer_cid": off})
    if r and "council board" in str(r.get("why") or ""):
        # told he sits at the board (the closed hall): the lord waits for the table to rise and
        # sends again, as a player would
        print(f"  [inquire] {r.get('why')}; waiting for the sitting to rise", flush=True)
        advance(s, _now(s) + datetime.timedelta(hours=3), step_min=20,
                stop=lambda n: not ((s.get("/api/room") or {}).get("council") or {}).get("room_id")
                or n.hour >= 12)
        r, err = _try(s.post, "/api/cases/inquire", {"case_id": cx.case_id, "officer_cid": off})
    check("e1 the order goes by_page (one line, no letter)", bool(r and r.get("route") == "by_page"), r or err)
    if not (r and r.get("ok")):
        return False
    f0, _ = _try(s.get, f"/api/cases/{cx.case_id}/file")
    state = {"arrived": None, "report": None}
    fails: List[Any] = []

    def watch(srv):
        f, _ = _try(srv.get, f"/api/cases/{cx.case_id}/file")
        js = _js(f)
        # the file as the lord holds it (cases_api.case_file): the officer is on the case once his
        # mission runs (people[].roles 'investigating', an 'inquiry' lead); his report has reached
        # the lord once its findings or the testimony it carried show (items by / told_by him)
        roles = next((p.get("roles") or [] for p in (f or {}).get("people") or [] if p.get("cid") == off), [])
        if state["arrived"] is None and "investigating" in roles:
            state["arrived"] = str(_now(srv))
        who = _walk_in(srv)
        if who:
            _try(srv.post, "/api/parley/leave", {})
        if state["arrived"] and state["report"] is None and (
                "reported" in roles or any(it.get("kind") == "finding" and it.get("by") == off
                                           for it in (f or {}).get("items") or [])):
            state["report"] = str(_now(srv))
        m, _ = _try(srv.get, "/api/matters")
        for x in (m or {}).get("notes") or []:
            if "could" in _js(x).lower() and cx.case_id in _js(x):
                fails.append(x)
    start = _now(s)
    advance(s, start + datetime.timedelta(hours=3), step_min=10, on_step=watch,
            stop=lambda n: state["arrived"] is not None)
    check("e2 the page arrives and the inquiry mission runs (the officer is on the case)",
          state["arrived"] is not None, {"failures": fails[:2], "file": _js(_try(s.get, f'/api/cases/{cx.case_id}/file')[0])[:500]})
    if state["arrived"] is None:
        return False
    # officer_missions._inquire_days: 3-6 days at work, then the report is carried home
    advance(s, start + datetime.timedelta(days=8), step_min=60, on_step=watch,
            stop=lambda n: state["report"] is not None)
    check("e3 the inquiry's report reaches the lord (findings on the case file)", state["report"] is not None,
          _js(_try(s.get, f"/api/cases/{cx.case_id}/file")[0])[:600])
    return True


def _file_suspects(cx: Ctx) -> List[str]:
    f, _ = _try(cx.s.get, f"/api/cases/{cx.case_id}/file")
    return [x.get("cid") for x in (f or {}).get("suspects") or [] if x.get("cid")]


def _ask_around(cx: Ctx, budget: int = 24) -> Optional[str]:
    """A whodunnit names no one at first (by design). The player's road to a suspect: walk to the
    people of his house (his council, then whoever the case file names) and ask each about each of
    the case's topics until testimony names someone (cases_api._suspects: `who`/`doer` refs heard).
    -> the first suspect's cid, or None when `budget` questions named no one."""
    s = cx.s
    tp, _ = _try(s.get, f"/api/cases/{cx.case_id}/topics")
    topics = [t.get("id") for t in (tp or {}).get("topics") or [] if t.get("id")]
    f, _ = _try(s.get, f"/api/cases/{cx.case_id}/file")
    people = list(cx.info["council"]) + [p.get("cid") for p in (f or {}).get("people") or [] if p.get("cid")]
    people = [c for c in dict.fromkeys(people) if c and c != cx.info["pid"]]
    asked = 0
    for who in people:
        room = cx.room_of(who)
        if not room:
            continue
        s.get(f"/api/dev/teleport/{room}")
        _try(s.get, f"/api/dev/fit_to_speak/{who}")
        r, err = _try(s.post, "/api/parley/initiate", {"npc_id": who, "type": "casual", "opener": ""}, timeout=120)
        for topic in topics:
            if asked >= budget:
                break
            asked += 1
            _try(s.post, "/api/chat", {"message": "", "to_npc": who, "tokens": [
                {"verb": "ask_matter", "case_id": cx.case_id, "topic": topic}]}, timeout=180)
            sus = _file_suspects(cx)
            if sus:
                print(f"  [ask-around] {who[:8]} on '{topic}' named {sus} ({asked} question(s))", flush=True)
                _try(s.post, "/api/parley/leave", {})
                cx.to_hall()
                return sus[0]
        _try(s.post, "/api/parley/leave", {})
        if asked >= budget:
            break
    print(f"  [ask-around] {asked} question(s) to {len(people)} soul(s) named no one; topics {topics}", flush=True)
    cx.to_hall()
    return None


def _another_inquiry(cx: Ctx) -> Optional[str]:
    """The first report named no one: the player keeps at it - sends ANOTHER inquiry (the case's
    courses offer it), from his hall, up to THREE inquiries in all (FR7: persistence pays; an
    officer not yet sent first, else one sent before), and waits on each report.
    -> a suspect the file names, or None."""
    s = cx.s
    tried: List[str] = []        # FR9: officers whose page never reached them (a page that gives up is no inquiry)
    sends = 0
    while len(cx.officers_sent) < 3 and sends < 5:
        n = len(cx.officers_sent) + 1
        sends += 1
        cx.to_hall()
        inv, _ = _try(s.get, f"/api/cases/{cx.case_id}/investigators")
        cands = [x.get("cid") or x.get("id") for x in (inv or {}).get("investigators") or []]
        ok = [c for c in cands if c and c != cx.info["pid"] and cx.room_of(c) and cx.room_of(c) != cx.hall]
        off = next((c for c in ok if c not in cx.officers_sent and c not in tried), None) \
            or next((c for c in ok if c not in tried), None) or (ok[0] if ok else None)
        if not off:
            print(f"  [inquire-{n}] no officer to send: {cands}", flush=True)
            return None
        r, err = _try(s.post, "/api/cases/inquire", {"case_id": cx.case_id, "officer_cid": off})
        print(f"  [inquire-{n}] {off[:8]}: {_js(r or err)[:200]}", flush=True)
        if not (r and r.get("ok")):
            return None

        def on_case(srv, off=off):
            f, _ = _try(srv.get, f"/api/cases/{cx.case_id}/file")
            return any(p.get("cid") == off and "investigating" in (p.get("roles") or [])
                       for p in (f or {}).get("people") or [])
        # FR9 (run fr8_count): inquiry 2's page searched 9 rooms and gave up (matter_post.page_order_failed
        # shows the player the failure); no mission ever ran, yet the old loop waited 8 days and counted
        # it as an inquiry that "named no one". As e2 does, wait for him to be on the case; if the page
        # never reached him, the lord sends again (another officer first), as a player would.
        advance(s, _now(s) + datetime.timedelta(hours=4), step_min=10, stop=lambda n_: on_case(s))
        if not on_case(s):
            print(f"  [inquire-{n}] the page never reached {off[:8]}: no inquiry ran; sending again", flush=True)
            tried.append(off)
            continue
        cx.officers_sent.append(off)

        def watch(srv):
            who = _walk_in(srv)
            if who:
                _try(srv.post, "/api/parley/leave", {})
        advance(s, _now(s) + datetime.timedelta(days=8), step_min=60, on_step=watch,
                stop=lambda n: bool(_file_suspects(cx)))
        sus = _file_suspects(cx)
        if sus:
            print(f"  [inquire-{n}] inquiry {n} of 3 UNMASKED: {sus}", flush=True)
            return sus[0]
        print(f"  [inquire-{n}] inquiry {n} named no one", flush=True)
    return None


def step_f(cx: Ctx) -> bool:
    """Table the case; at the next sitting the chamber shows its courses; carry charge by decree."""
    s = cx.s
    if not cx.suspect:
        cx.suspect = (_file_suspects(cx) or [None])[0] or _ask_around(cx) or _another_inquiry(cx)
    check("f0 a soul in question to charge (testimony or the inquiry's report named someone)",
          bool(cx.suspect), "no road named a suspect: see [ask-around]")
    m, _ = cx.timed_get("/api/matters")
    # FR12: the case's OWN card (id case:<case id>) - a council recommendation on the case also
    # names its id; fall back to any card naming it
    _ms = (m or {}).get("matters") or []
    card = next((x for x in _ms if x.get("id") == f"case:{cx.case_id}"), None) \
        or next((x for x in _ms if cx.case_id in _js(x)), None)
    print(f"  [cards] naming the case: {[(x.get('id'), x.get('kind')) for x in _ms if cx.case_id in _js(x)]}",
          flush=True)
    verbs = [v.get("id") for v in (card or {}).get("verbs") or []]
    # 'Put to the council' on a case asks WHICH motion (matters.act: needs choice): the player picks
    # one of the table verb's enabled choices - charge when he has someone to charge, else the first
    tv = next((v for v in (card or {}).get("verbs") or [] if v.get("id") == "table"), {}) or {}
    tch = [c for c in tv.get("choices") or [] if c.get("enabled", True)]
    print(f"  [table] choices: {[(c.get('id'), c.get('enabled', True)) for c in tv.get('choices') or []]}", flush=True)
    # FR10: charge_suspect, not press_case: a tabled press ('Bring them to answer') loses the case at the
    # sitting (run fr10_steward_skim: f3-f5 red, no courses) - reported to the orchestrator, not hidden here
    # FR12: --press tables 'Bring them to answer' (press_case) when offered, so that road stays covered
    want = "press_case" if "--press" in sys.argv else "charge"
    _nob = cx.info.get("nobles") or set()

    def _accused_of(c):
        a = c.get("args") or {}
        return str(a.get("accused_cid") or a.get("doer_id") or "")
    tch = [c for c in tch if _accused_of(c) not in _nob] + [c for c in tch if _accused_of(c) in _nob]
    pick = next((c for c in tch if want in str(c.get("id")) or want in str(c.get("kind"))), None) \
        or next((c for c in tch if "charge" in str(c.get("id")) or "charge" in str(c.get("kind"))), None) \
        or (tch[0] if tch else None)
    print(f"  [table] picked: {(pick or {}).get('id')}", flush=True)
    act = {"matter_id": (card or {}).get("id", ""), "verb": "table"}
    if pick:
        act["args"] = {"choice": pick.get("id")}
    r, err = _try(s.post, "/api/matters/act", act)
    check("f1 the case is tabled ('Put it to the council')", bool(r and r.get("ok")),
          {"verbs": verbs, "choices": tv.get("choices"), "res": r or err})
    now = _now(s)
    day = now.date()
    while True:
        if day.weekday() in (0, 2) and (day > now.date() or now.hour < 8):
            break
        day += datetime.timedelta(days=1)
    conv = _sit(cx, (card or {}).get("id", ""), _at(day, 9, 0))
    check("f2 the next sitting convenes", bool(conv and conv.get("convened")), conv)
    if not (conv and conv.get("convened")):
        return False
    st = s.get("/api/council/state") or {}
    check("f3 the council state shows the SAME case id", cx.case_id in _js(st), _js(st)[:500])
    mid = (card or {}).get("id", "")
    prop, err = _try(s.post, "/api/council/propose", {"matter_id": mid}, timeout=180)
    st = s.get("/api/council/state") or {}
    courses = st.get("matter_choices") or st.get("courses") or []
    kinds = [((c.get("spec") or {}).get("kind") or c.get("id") or c.get("kind")) for c in courses]
    print(f"  [chamber] courses: {kinds}", flush=True)
    check("f4 the chamber shows the case's courses (inquire/audit/search/watch/letters/charge/close)",
          sum(1 for k in ("inquire", "audit", "search", "watch", "letter", "charge", "close")
              if k in _js(kinds)) >= 4, {"propose": prop or err, "kinds": kinds})
    _pk = str((pick or {}).get("kind") or "")
    charge = (next((c for c in courses if (c.get("spec") or {}).get("kind") == _pk), None)
              if _pk == "press_case" else None) \
        or next((c for c in courses if "charge" in _js(c.get("spec") or c)), None)
    # never decree with no charge course in hand: a spec-less decree carries whatever motion stands
    # on the table (run 6 decreed the garrison's under-strength motion)
    # the tabled motion IS the charge when he tabled it so (f1 picks charge when offered): propose put
    # it up as the standing question (phase debate) and his decree carries THAT (main.council_decree
    # step 3); a spec'd decree is only for a course picked in the matter phase (step 2)
    _ca = ((charge or {}).get("spec") or {}).get("args", {})
    acc_nm = str(_ca.get("accused_name") or _ca.get("doer_name") or "")
    standing = bool(charge and prop and prop.get("phase") == "debate" and acc_nm
                    and acc_nm in str(prop.get("motion") or ""))
    dec, err = ((_try(s.post, "/api/council/decree", {"carry": True}, timeout=180) if standing else
                 _try(s.post, "/api/council/decree", {"carry": True, "spec": charge.get("spec"),
                                                      "matter_id": mid}, timeout=180))
                if charge else (None, "no charge course in the chamber"))
    _pa = (((pick or {}).get("args") or {}) if standing else
           (((charge or {}).get("spec") or {}).get("args") or {}))
    cx.charged = str(_pa.get("accused_cid") or _pa.get("doer_id") or "") or None
    check("f5 'charge <suspect>' carried by decree and applied",
          bool(dec and dec.get("carried") and (dec.get("applied") or {}).get("ok")),
          {"charge": charge, "decree": dec or err})
    _try(s.post, "/api/council/adjourn", {}, timeout=180)
    f, err = _try(s.get, f"/api/cases/{cx.case_id}/file")
    check("f6 the case is `accused`", _case_state(f) == "accused", {"state": _case_state(f), "err": err})
    jc, _ = _try(s.get, "/api/justice/cases")
    # the Moot Roll (justice_api.get_cases): {heard, read, ...} rows {id, state, ...} from the docket of
    # the counties he holds; the hearing in HIS hall on Friday is step g's (g1)
    row = next((c for c in ((jc or {}).get("heard") or []) + ((jc or {}).get("read") or [])
                if c.get("id") == cx.case_id), None)
    check("f7 ...on HIS moot (the case is on his Moot Roll, to be heard or read)", bool(row),
          {"heard": [c.get("id") for c in (jc or {}).get("heard") or []],
           "read": [c.get("id") for c in (jc or {}).get("read") or []]})
    cx.to_hall()
    return _case_state(f) == "accused"


def step_g(cx: Ctx) -> bool:
    """Friday: the moot; convene; proceed; a doom -> a judgement deed; settled; On record."""
    s = cx.s
    now = _now(s)
    fri = now.date() + datetime.timedelta(days=(4 - now.date().weekday()) % 7)
    if fri == now.date() and now.hour >= 9:
        fri += datetime.timedelta(days=7)
    cx.to_hall()
    advance(s, _at(fri, 8, 50), step_min=60)
    cx.to_hall()
    advance(s, _at(fri, 9, 5), step_min=5)
    mt = (s.get("/api/room") or {}).get("moot") or {}
    check("g1 the moot sits on Friday in his hall with the case to hear", bool(mt) and mt.get("heard"), mt)
    conv, err = _try(s.post, "/api/moot/convene", {}, timeout=240)
    check("g2 the moot convenes", bool(conv and conv.get("convened")), conv or err)
    if not conv:
        return False
    court = conv.get("court") or {}
    for _ in range(16):
        if (s.get("/api/moot/state") or {}).get("awaiting_doom"):
            break
        pr, err = _try(s.post, "/api/moot/proceed", {}, timeout=240)
        if err:
            print(f"  [moot] proceed: {err}", flush=True)
            break
        court = pr.get("court") or court
    st = s.get("/api/moot/state") or {}
    chips = [c.get("verb") for c in (st.get("chips") or court.get("chips") or [])]
    doom = next((v for v in chips if str(v).startswith("doom_")), None) or ("acquit" if "acquit" in chips else None)
    check("g3 the court awaits the judge's doom, with dooms to speak", bool(st.get("awaiting_doom") and doom),
          {"state": _js(st)[:400], "chips": chips})
    if not doom:
        return False
    dm, err = _try(s.post, "/api/moot/doom", {"verb": doom}, timeout=240)
    check(f"g4 the doom ({doom}) is spoken", bool(dm) and not err, dm or err)
    _try(s.post, "/api/moot/adjourn", {}, timeout=240)
    dd, _ = _try(s.get, "/api/deeds")
    check("g5 a `judgement` deed is in his book", "judgement" in _js(dd), _js(dd)[:300])
    f, err = _try(s.get, f"/api/cases/{cx.case_id}/file")
    check("g6 the case is settled", _case_state(f) in ("settled", "closed", "judged", "done"),
          {"state": _case_state(f), "err": err})
    doomed = cx.charged or cx.suspect
    if doomed:
        dos, err = _try(s.get, f"/api/character/{doomed}/dossier")
        # the dossier's field is `public_record` ([{deed_id, line, minute}], deeds_api.public_record;
        # CharacterCard.ts reads d.public_record), not the UI label: it must list the judgement
        pr = (dos or {}).get("public_record") or []
        jd = [e for e in pr if isinstance(e, dict) and e.get("line")
              and e.get("deed_id") and e.get("deed_id") != cx.deed]   # a doom, not the crime
        check("g7 the doomed soul's dossier public_record lists the judgement", bool(jd),
              err or {"public_record": pr, "keys": sorted((dos or {}).keys())[:40]})
    return True


def step_h(cx: Ctx) -> None:
    for p in ("/api/parley/deeds", "/api/matters"):
        cx.timed_get(p)
        cx.timed_get(p)
    for p in ("/api/parley/deeds", "/api/matters"):
        t = cx.timing.get(p, 0.0)
        check(f"h {p} worst wall time <= {STALL_S}s ({t:.2f}s)", t <= STALL_S, f"{t:.2f}s")


# --------------------------------------------------------------------------- one world

def run_world(rank: str, src: str, keep: bool, full: bool, sync: bool) -> None:
    from db.llm_stub import LLMStub
    tag = rank + ("" if sync else "/async")
    _WORLD[0] = tag
    work = os.path.join(_work_base(), "runs", f"{rank}_{'sync' if sync else 'async'}_{os.getpid()}")
    shutil.rmtree(work, ignore_errors=True)
    sh.copy_world(src, work)
    info = _read_world(work)
    print(f"[{tag}] lord {info['pid'][:8]} titles {info.get('titles')} opening crime "
          f"{info.get('issue_kind')} deeds {info.get('deed_ids')}", flush=True)
    stub = LLMStub().start()
    env = {"SOVEREIGN_LLM_BASE_URL": stub.base_url,
           "SOVEREIGN_SYNC_DAY_PASSES": "1" if sync else "0"}
    t0 = time.monotonic()
    try:
        with sh.ScenarioServer(_BACKEND, work, probe=True, no_llm=True, extra_env=env) as s:
            cx = Ctx(s, info, stub)
            for name, fn in (("a", step_a), ("b", step_b)) + ((("c", step_c), ("d", step_d), ("e", step_e),
                                                                ("f", step_f), ("g", step_g)) if full else ()):
                try:
                    ok = fn(cx)
                except Exception as exc:
                    import traceback
                    traceback.print_exc()
                    check(f"{name}! the step ran to its end", False, f"{type(exc).__name__}: {exc}")
                    ok = False
                if name in ("b", "c") and not ok:
                    skip("c-g", "no case to walk (an earlier step failed)")
                    break
            step_h(cx)
            tail = s.log_text()
            errs = [ln for ln in tail.splitlines() if "Traceback" in ln or "ERROR" in ln][:12]
            if errs:
                print(f"[{tag}] server log errors:\n  " + "\n  ".join(errs), flush=True)
    finally:
        stub.stop()
        print(f"[{tag}] {time.monotonic() - t0:.0f}s; log {work}\\backend.log", flush=True)
        if not keep:
            shutil.rmtree(work, ignore_errors=True)


def main() -> None:
    keep = "--keep" in sys.argv
    only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
    if "--kind" in sys.argv:
        os.environ["SOVEREIGN_OPENING_KIND"] = sys.argv[sys.argv.index("--kind") + 1]
    ranks = [r for r in RANKS if not only or r == only]
    srcs = {r: forge(r, "--reforge" in sys.argv) for r in ranks}
    if "--forge-only" in sys.argv:
        return
    for r in ranks:
        run_world(r, srcs[r], keep, full=True, sync=True)
    if "--skip-async" not in sys.argv:
        run_world(ranks[0], srcs[ranks[0]], keep, full=False, sync=False)
    print("\n| world | step | result | evidence |\n|---|---|---|---|")
    for w, st, res, ev in STEPS:
        print(f"| {w} | {st} | {res} | {ev[:240].replace('|', '/')} |")
    nf = sum(1 for x in STEPS if x[2] == "FAIL")
    print(f"\n{sum(1 for x in STEPS if x[2] == 'PASS')} passed, {nf} failed, "
          f"{sum(1 for x in STEPS if x[2] == 'SKIP')} skipped", flush=True)
    sys.exit(1 if nf else 0)


if __name__ == "__main__":
    main()
