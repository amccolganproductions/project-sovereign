"""
calendar_view.py - THE CALENDAR READ (calendar epic P1, plan sections A and B).

PURE GATHERING. No writes to Kuzu, no new store, no schema change. Everything
here is read off the rules that already exist (religion_calendar, finance_model,
council_session, justice_model, church_court, schedule_model, world_clock) and
off the rows the game already keeps (EventNodes, kin edges, CaseNodes, wars,
the player's own journey). Two payloads:

  month_view(conn, player_id, from_date, days) -> {today, days: [{iso, weekday,
      entries: [Entry]}]}                          (GET /api/calendar)
  day_view(conn, player_id, date)              -> {iso, weekday, sun, rows}
                                                  (GET /api/calendar/day)

Entry = {kind, title, minute?, until?, place?, place_id?, who?: [{cid, name,
         answer?}], ref?, mine}

PAST / TODAY / FUTURE (the plan's review bullet)
  * a day BEFORE today shows only what was HELD: resolved EventNodes. Never an
    arithmetic ghost - the rules did not necessarily run on that day.
  * TODAY merges the minted EventNodes over the rules: a council that is
    already `resolved` reads "has risen"; a minted sitting keeps its own hour
    (a late-seeded council opens at the next whole hour, not at nine).
  * a FUTURE day is arithmetic plus the lord's appointments. Future recurring
    sittings are NOT in the DB (drama_engine.ensure_seeded mints only up to
    today), so they are computed from the rules here.

FOG OF WAR (the user's world is fog-of-war everywhere)
  * feasts: the lord's OPEN faith and the county faith only. The SECRET faith
    is never read (SECRETLY_FOLLOWS is not touched by this module).
  * birthdays: living souls in a relationship WITH THE PLAYER (the
    `_KIN_BDAY_QUERIES` shapes from main.py, copied here and centred on the
    lord - main.py is not imported).
  * per-soul deadlines: the lord's own / his household's only (the geld of his
    seat, a summons against him, his wife's KNOWN pregnancy, the gaol term of
    the lord and his kin, a blood-price where he is accused or accuser, a truce
    where his own titles are a party).
  * weddings: upcoming weddings of the lord, his close kin, and his
    household only (read from BETROTHED_TO.wed_day for living pairs).
  * journeys: the lord's own row only (rider_fog.mask always shows the lord's
    own row and masks every other rider; this module does not unmask any).
  * an appointment invitee's answer shows only once `word_at` has passed;
    until then the answer reads 'sent'.
"""
import datetime
import json

from db import religion_calendar as rcal

MAX_DAYS = 62
DEFAULT_DAYS = 35

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
            "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")

def promise_word(conn, a, b, word):
    """'promised match' stands ONLY while either party is a minor (or has no
    known birth: the minor fence, contact_engine.romance_barred); two adults
    are 'betrothed'. Any other word passes through."""
    if word != "promised match":
        return word
    try:
        from db import contact_engine as ce
        return "promised match" if ce.romance_barred(conn, a, b) else "betrothed"
    except Exception:
        return "promised match"


# The shapes of main.py's _KIN_BDAY_QUERIES, copied (not imported), each tagged
# with the relation word and whether it is HOUSEHOLD (family) or merely a bond.
_KIN_BDAY_QUERIES = (
    ("MATCH (c:Character {id: $id})-[:MARRIED_TO]-(k:Character)",
     lambda g: "husband" if g == "Male" else "wife", True),
    ("MATCH (c:Character {id: $id})-[:BETROTHED_TO]-(k:Character)",
     lambda g: "promised match", False),
    ("MATCH (c:Character {id: $id})-[:IS_PARENT_OF]->(k:Character)",
     lambda g: "son" if g == "Male" else "daughter", True),
    ("MATCH (k:Character)-[:IS_PARENT_OF]->(c:Character {id: $id})",
     lambda g: "father" if g == "Male" else "mother", True),
    ("MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}), "
     "(p)-[:IS_PARENT_OF]->(k:Character)",
     lambda g: "brother" if g == "Male" else "sister", True),
    ("MATCH (c:Character {id: $id})-[:IS_LOVER]-(k:Character)",
     lambda g: "lover", False),
    ("MATCH (c:Character {id: $id})-[:IS_FRIEND]-(k:Character)",
     lambda g: "dear friend", False),
    ("MATCH (c:Character {id: $id})-[:IS_RIVAL]-(k:Character)",
     lambda g: "rival", False),
)
# The bonds among those (not blood, not a promised match): shown only for a
# soul the lord has met and can name.
_BOND_WORDS = {"lover", "dear friend", "rival"}

_APPT_LIVE = ("scheduled", "gathering", "open")
_SITTING_TYPES = {
    "council_sitting": "council",
    "moot_sitting": "moot",
    "shire_sitting": "shire",
}


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _as_date(d):
    if isinstance(d, datetime.datetime):
        return d.date()
    if isinstance(d, datetime.date):
        return d
    if isinstance(d, int):
        return datetime.date.fromordinal(d)
    return datetime.date.fromisoformat(str(d)[:10])


def _ordinal(n):
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def long_date(d):
    """'Monday, the 2nd of January, 1066' - the client has no month names."""
    return (f"{WEEKDAYS[d.weekday()]}, the {_ordinal(d.day)} of "
            f"{MONTHS[d.month - 1]}, {d.year}")


def _clock(conn):
    """(date, minute-of-day) of the world clock; fail-soft to 1066-01-01 08:00."""
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not row or not row[0]:
        return datetime.date(1066, 1, 1), 480
    return _as_date(row[0]), (480 if row[1] is None else int(row[1]))


def _jload(raw):
    try:
        v = json.loads(raw) if raw else {}
        return v if isinstance(v, dict) else {}
    except (TypeError, ValueError):
        return {}


def _name_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return (row[0] or "") if row else ""


def _seat(conn, pid):
    """{fort_id, fort_name, county_id}: the keep the lord HOLDS (the seat of
    his highest-listed title), else the fort he stands in, else empty."""
    fort = None
    try:
        from db import finance_engine as fe
        for (tid,) in _rows(
                conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->"
                      "(t:TitleNode) RETURN t.id ORDER BY t.id", {"id": pid}):
            fort = fe._seat_fort(conn, tid)
            if fort:
                break
    except Exception:
        fort = None
    if not fort:
        # where he is: walk CONTAINS up from his room to a Fortification
        row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                         "(l:LocationNode) RETURN l.id", {"id": pid})
        cur = row[0] if row else None
        for _hop in range(5):
            if not cur:
                break
            t = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                     {"id": cur})
            if t and t[0] == "Fortification":
                fort = cur
                break
            up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                            "(l:LocationNode {id: $id}) RETURN p.id "
                            "ORDER BY p.id", {"id": cur})
            cur = up[0] if up else None
    if not fort:
        return {"fort_id": "", "fort_name": "", "county_id": ""}
    nm = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
              {"id": fort})
    county = ""
    try:
        from db import justice_engine as je
        county = je.county_of(conn, fort) or ""
    except Exception:
        county = ""
    return {"fort_id": fort, "fort_name": (nm[0] if nm else "") or "",
            "county_id": county}


def _room_named(conn, fort_id, pattern):
    """(room_id, name) of a Room two CONTAINS-hops under the fort, or None."""
    if not fort_id:
        return None
    row = _one(conn,
               "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
               "(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
               "WHERE r.type = 'Room' AND r.name =~ $pat "
               "RETURN r.id, r.name ORDER BY r.id LIMIT 1",
               {"f": fort_id, "pat": pattern})
    return (row[0], row[1]) if row else None


class _Ctx:
    """Everything the day-by-day gather needs, read ONCE per request."""

    def __init__(self, conn, pid):
        self.conn = conn
        self.pid = pid
        self.today, self.minute = _clock(conn)
        self.now_abs = self.today.toordinal() * 1440 + self.minute
        self.seat = _seat(conn, pid)
        fort = self.seat["fort_id"]
        # --- faiths: the open faith and the county faith, NEVER the secret
        self.faiths = []
        self.open_faith = None
        try:
            from db import religion as _rel
            of = _rel.religion_of(conn, pid)[0]
            self.open_faith = of
            if of:
                self.faiths.append(of)
            cf = _rel.county_faith(conn, fort) if fort else None
            if cf and cf not in self.faiths:
                self.faiths.append(cf)
        except Exception:
            pass
        # --- rooms
        self.council_room = None
        self.court_room = None
        self.chapel = None
        self.hall = None
        try:
            from db import council_session as cs
            self.council_room = cs.council_room(conn, fort) if fort else None
        except Exception:
            pass
        try:
            from db import moot_session as ms
            self.court_room = ms.moot_room(conn, fort) if fort else None
        except Exception:
            self.court_room = None
        self.hall = (_room_named(conn, fort, r".*[Gg]reat [Hh]all.*")
                     or self.court_room)
        self.chapel = _room_named(conn, fort, r".*([Cc]hapel|[Cc]hantry).*")
        # --- the seat town's market
        self.market_sid = ""
        self.market_name = ""
        if self.seat["county_id"]:
            try:
                from db import clergy_gen
                town = clergy_gen._county_town(conn, self.seat["county_id"])
                if town:
                    self.market_sid, self.market_name = town[0], town[1] or ""
            except Exception:
                pass
        # --- the lord's OWN TOWNS (Living Towns, db/town_fair.py): the town of the seat's county and of
        # every county he holds directly - their fair, and their feast's procession, are on his calendar
        self.own_towns = []
        try:
            from db import clergy_gen, conversion
            counties = [self.seat["county_id"]] if self.seat["county_id"] else []
            for loc, _tid in conversion.held_counties(conn, pid):
                if loc not in counties:
                    counties.append(loc)
            for co in counties:
                town = clergy_gen._county_town(conn, co)
                if town and town[0] not in {t[0] for t in self.own_towns}:
                    self.own_towns.append((town[0], town[1] or "the town"))
        except Exception:
            self.own_towns = []
        # --- the villages of the seat county: their manor courts (db/village_life.py) are the county's
        # custom, always on the calendar
        self.own_villages = []
        try:
            from db import village_life
            self.own_villages = village_life.courts_places(conn, pid)
        except Exception:
            self.own_villages = []
        # --- the seat town's day of rest, by the town's own (county) faith; read once
        self.rest_day = None
        if self.market_sid:
            try:
                from db import holy_day
                wd = holy_day.weekly_day(holy_day.place_faith(conn, self.market_sid))
                if wd and not wd["secret"]:
                    self.rest_day = wd
            except Exception:
                self.rest_day = None
        # --- church court sits only where the county keeps a head
        self.church_court = False
        self.church_place = ""
        self.church_place_id = None
        try:
            from db import church_court as cc, church_session as chs
            _cseat = cc.seat_of(conn, self.seat["county_id"]) if self.seat["county_id"] else None
            if _cseat:
                self.church_court = True
                self.church_place = chs.seat_place_label(conn, _cseat)
                self.church_place_id = _cseat.get("structure_id") or _cseat.get("settlement_id") or None
        except Exception:
            pass
        # --- the lord's own birth, and the souls he keeps count of
        self.kin = self._kin()
        self.deadlines = self._deadlines()
        self.weddings = self._weddings()
        # the rites of the towns he has been INVITED to (db/town_rites.py): only once the family's
        # letter is opened
        self.rites = []
        try:
            from db import town_rites
            self.rites = town_rites.calendar_lines(conn, pid, self.today.toordinal())
        except Exception as exc:
            print(f"[calendar] town rites unread: {exc}")
        self._nodes = {}     # ordinal -> [event dicts]
        # B9: the reeves' knowledge - merchants staying in his towns, his own counties' works in hand
        self.merchants = self._merchant_stays()
        self.works = self._works_in_hand()
        self._promised = None    # {ordinal: [matter id]}, read once, lazily
        self._titles = None      # {matter id: line}: the docket, fetched ONLY when a deferral falls in view
        self.visits = self._visits()
        self.setouts = self._setouts()

    # -- the reeves' reckonings (B9) ---------------------------------------
    def _own_counties(self):
        """The counties of his own lands: the seat's and every one he holds directly."""
        out = [self.seat["county_id"]] if self.seat["county_id"] else []
        try:
            from db import conversion
            for loc, _tid in conversion.held_counties(self.conn, self.pid):
                if loc not in out:
                    out.append(loc)
        except Exception:
            pass
        return out

    def _merchant_stays(self):
        """[(arrive_ord, depart_ord, town_sid, town_name, good)] of merchants staying in a town of his
        OWN lands (econ_state["merchant_stays"], the one store); a stay elsewhere is not his reeve's news."""
        out = []
        try:
            from db import econ, merchant_stay as ms
            stays = ms._stays(econ.load(self.conn))
            if not stays:
                return out
            mine = set(self._own_counties())
            for _mid, st in stays.items():
                sid = str(st.get("dst_sid") or "")
                a, z = int(st.get("arrive_day") or 0), int(st.get("depart_day") or 0)
                if not sid or not a or ms.county_of(self.conn, sid) not in mine:
                    continue
                r = _one(self.conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": sid})
                out.append((a, max(a, z), sid, (r[0] if r and r[0] else "the town"),
                            _good_words(str(st.get("good") or ""))))
        except Exception as exc:
            print(f"[calendar] merchant stays unread: {exc}")
        return out

    def _works_in_hand(self):
        """[(county_name, work_name, finish_ord or None)]: the works in hand in his own counties. Each
        remaining week lands on the weekly works day (finance_engine: d_ord % 7 == 3); a work whose
        instalment went unpaid is STALLED and has no date."""
        out = []
        try:
            from db import finance_works as fw
            cursor = {}
            try:
                cursor = fw._load_state(self.conn).get("works_week") or {}
            except Exception:
                pass
            today = self.today.toordinal()
            for cid in self._own_counties():
                act = fw.works_of(fw._county_blob(self.conn, cid))["active"]
                if not act or act.get("key") not in fw.WORKS:
                    continue
                spec = fw.WORKS[act["key"]]
                cname = fw._county_name(self.conn, cid) or "the county"
                if int(act.get("stalled") or 0) >= 1:
                    out.append((cname, spec["name"], None))
                    continue
                needed = fw._weeks_needed(
                    self.conn, cid, dict(spec, weeks=int(act.get("weeks") or spec["weeks"])))
                rem = max(1, needed - int(act.get("weeks_done") or 0))
                nxt = today + (3 - today) % 7
                if int(cursor.get(cid, -1)) >= nxt // 7:
                    nxt += 7             # this week's sweep has run
                out.append((cname, spec["name"], nxt + (rem - 1) * 7))
        except Exception as exc:
            print(f"[calendar] works unread: {exc}")
        return out

    def promised_on(self, d_ord):
        """[matter line] he deferred to this day. deferred_map is cheap; the docket (expensive, cached)
        is asked ONLY when a deferral falls on a day being drawn."""
        if self._promised is None:
            self._promised = {}
            try:
                from db import matters
                for mid, until in (matters.deferred_map(self.conn) or {}).items():
                    self._promised.setdefault(int(until), []).append(mid)
            except Exception as exc:
                print(f"[calendar] deferrals unread: {exc}")
        ids = self._promised.get(d_ord)
        if not ids:
            return []
        if self._titles is None:
            self._titles = {}
            try:
                from db import matters
                for m in matters.cached_docket(self.conn, self.pid):
                    self._titles[m["id"]] = m.get("line") or ""
            except Exception as exc:
                print(f"[calendar] docket unread: {exc}")
        return [(i, self._titles[i]) for i in sorted(ids) if self._titles.get(i)]

    # -- visits ----------------------------------------------------------
    def _visits(self):
        """The lord's FOGGED visits (visits.mine - its fog, not ours), read
        ONCE and indexed by every day ordinal of the stay: {ord: [(visit,
        phase)]}, phase one of arrive / stay / depart."""
        out = {}
        try:
            from db import visits
            vs = visits.mine(self.conn, self.pid)
        except Exception as exc:
            print(f"[calendar] visits unread: {exc}")
            return out
        for v in vs:
            a = int(v["arrive_day"])
            z = max(a, int(v["depart_day"]))
            if not a:
                continue
            if v["state"] == "proposed":
                out.setdefault(a, []).append((v, "arrive"))   # not agreed: the one day
                continue
            for day in range(a, z + 1):
                phase = "arrive" if day == a else ("depart" if day == z else "stay")
                out.setdefault(day, []).append((v, phase))
        return out

    def _setouts(self):
        """{visit_id: plan} - for each visit with the lord as GUEST, agreed or
        proposed, the latest hour he must set out to reach the host's keep by
        dusk of arrive_day. ONE estimate per visit per build (visits.mine's
        list is already in self.visits), never per day. plan = {road, ord,
        minute, late, ...} or {road: False} when no road is found."""
        out = {}
        for lst in self.visits.values():
            for v, _phase in lst:
                if v["id"] in out or v.get("role") != "guest":
                    continue
                if v.get("state") not in ("agreed", "proposed"):
                    continue
                try:
                    out[v["id"]] = _setout_plan(self, v)
                except Exception as exc:
                    print(f"[calendar] set-out unread: {exc}")
                    out[v["id"]] = {"road": False}
        return out

    # -- people ----------------------------------------------------------
    def _acquainted(self, cid):
        """Has the lord met this soul AND can he name them? Two point reads -
        asked only for a bond's few souls, never the whole household."""
        try:
            from db import name_knowledge as _nk
            met = _one(self.conn,
                       "MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character {id: $b}) "
                       "RETURN 1", {"a": self.pid, "b": cid}) is not None
            return met and _nk.knows_name(self.conn, self.pid, cid)
        except Exception:
            return False

    def _kin(self):
        """[{cid, name, dob, word, family}]: the lord and the living souls in
        a relationship with him. Deduped on cid (first shape wins)."""
        conn, pid = self.conn, self.pid
        out, seen = [], set()
        me = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.dob",
                  {"id": pid})
        if me and me[1]:
            out.append({"cid": pid, "name": me[0] or "", "dob": me[1],
                        "word": "self", "family": True})
        seen.add(pid)
        for match, word, family in _KIN_BDAY_QUERIES:
            try:
                rows = _rows(
                    conn,
                    match + " WHERE k.id <> $id AND "
                    "coalesce(k.is_dead, false) = false "
                    "RETURN DISTINCT k.id, k.name, k.gender, k.dob",
                    {"id": pid})
            except Exception:
                continue
            for kid, knm, kg, kdob in rows:
                if kid in seen:
                    continue
                # A BOND IS NOT AN ACQUAINTANCE (10-23): a rival he has never
                # met or cannot name keeps her name and birthday off his days
                # (the month view printed "Nest Hale's birthday (rival, turns
                # 30)" for a woman his dossier calls "A woman").
                if word(kg) in _BOND_WORDS and not self._acquainted(kid):
                    continue
                seen.add(kid)
                out.append({"cid": kid, "name": knm or "", "dob": kdob,
                            "word": promise_word(conn, pid, kid, word(kg)),
                            "family": family})
        return out

    # -- deadlines -------------------------------------------------------
    def _deadlines(self):
        """[(ordinal, title, who)] - only the lord's own / his household's."""
        conn, pid = self.conn, self.pid
        out = []
        # the geld of his seat (the reeve collects GELD_AUTO_DAYS after the call)
        try:
            from db import finance_engine as fe
            from db import finance_model as fm
            g = (fe._load_state(conn).get("geld") or {}).get("pending")
            if g and g.get("day") is not None:
                out.append((int(g["day"]) + int(fm.GELD_AUTO_DAYS),
                            "The reeve collects the geld unpaid", []))
        except Exception:
            pass
        # a war summons against him (summons_state is the YOUR PART card)
        try:
            from db import war_engine as we
            s = we.summons_state(conn, known_only=True)
            if s and not s.get("answer") and s.get("due_day"):
                out.append((int(s["due_day"]), "The muster closes - your "
                            "answer is owed", []))
        except Exception:
            pass
        # his wife's pregnancy, once KNOWN (the dossier's own gate)
        try:
            from db import lifecycle_engine as lc
            cands = [pid] + [k["cid"] for k in self.kin
                             if k["word"] == "wife"]
            for cid in cands:
                gender = _one(conn, "MATCH (c:Character {id: $id}) "
                                    "RETURN c.gender", {"id": cid})
                if not gender or gender[0] != "Female":
                    continue
                p = lc.pregnancy_of(conn, cid)
                # the dossier's own gate: ANOTHER woman's belly must SHOW
                # (player_api._pregnancy_view); the lord herself knows.
                if p and p.get("due") and (
                        p.get("known") if cid == pid else p.get("shows")):
                    nm = _name_of(conn, cid)
                    out.append((_as_date(p["due"]).toordinal(),
                                ("Your child is due" if cid == pid else
                                 f"{nm}'s child is due"),
                                [{"cid": cid, "name": nm}]))
        except Exception:
            pass
        # the gaol term of the lord and his family
        try:
            household = [pid] + [k["cid"] for k in self.kin
                                 if k["family"] and k["cid"] != pid]
            for cid, nm, until in _rows(
                    conn, "MATCH (c:Character) WHERE c.id IN $ids "
                          "AND coalesce(c.gaoled_until_day, 0) > 0 "
                          "RETURN c.id, c.name, c.gaoled_until_day",
                    {"ids": household}):
                title = ("Your gaol term ends" if cid == pid
                         else f"{nm}'s gaol term ends")
                out.append((int(until), title, [{"cid": cid, "name": nm or ""}]))
        except Exception:
            pass
        # a blood-price where the lord is accused or accuser
        try:
            for cid_, state, det in _rows(
                    conn, "MATCH (k:CaseNode) WHERE (k.accused_id = $p OR "
                          "k.accuser_id = $p) AND k.state IN "
                          "['grievance', 'accused', 'bound_over'] "
                          "RETURN k.id, k.state, k.detail ORDER BY k.id",
                    {"p": pid}):
                d = _jload(det)
                if d.get("due_day") and d.get("wergild") \
                        and not d.get("wergild_denied"):
                    # NOT BEFORE WORD OF IT REACHES HIM (Living Towns review, 2026-11-09): a
                    # case the law opened in his name showed its day in his calendar while
                    # the word was still on the road. justice_engine.lord_told is the one
                    # test (against him, told, or the deed known to him by any road).
                    try:
                        from db import justice_engine as _je_cal
                        if not _je_cal.lord_told(conn, pid, _je_cal.case_of(conn, cid_)):
                            continue
                    except Exception:
                        pass
                    out.append((int(d["due_day"]),
                                "The blood-price must be answered", []))
        except Exception:
            pass
        # a truce where his own titles are a party
        try:
            from db import war_engine as we
            _p, tids = we._player_and_titles(conn)
            if tids:
                for xid, xn, yid, yn, until in _rows(
                        conn, "MATCH (x:TitleNode)-[tr:TRUCE_WITH]->"
                              "(y:TitleNode) WHERE x.id IN $t OR y.id IN $t "
                              "RETURN x.id, x.name, y.id, y.name, tr.until_day "
                              "ORDER BY x.id, y.id", {"t": tids}):
                    if until is None:
                        continue
                    other = yn if xid in tids else xn
                    out.append((int(until), f"The truce with {other} runs out",
                                []))
        except Exception:
            pass
        # his own orders at a clothier's or a smith's (db/commissions.py): on the due day, and,
        # the lord having ridden away, on every day it then waits (the calendar has no past, so
        # a late order shows on today until it is collected).
        try:
            from db import commissions
            for ordn, title in commissions.calendar_lines(conn, pid, self.today.toordinal()):
                out.append((int(ordn), title, []))
        except Exception:
            pass
        try:
            for _eid, lcid, absm, raw_d in _rows(conn, "MATCH (e:EventNode) WHERE e.type = 'homage_due' AND e.subject_id = $p AND e.state IN ['open', 'scheduled', 'pending'] RETURN e.id, e.target_id, e.abs_minute, e.detail ORDER BY e.abs_minute, e.id", {"p": pid}):
                hd = _jload(raw_d); due = int(hd.get("due_day") or (int(absm or 0) // 1440))
                if due:
                    lnm = hd.get("liege_name") or _name_of(conn, lcid) or "your liege"
                    out.append((due, f"Homage due to {lnm}", [{"cid": lcid, "name": lnm}] if lcid else []))
        except Exception: pass
        return out

    # -- weddings --------------------------------------------------------
    def _weddings(self):
        """[(ordinal, title, who)] - upcoming weddings of the lord, his close
        kin, and his household."""
        conn, pid = self.conn, self.pid
        out, seen_pairs = [], set()
        household = set([pid] + [k["cid"] for k in self.kin
                                 if k.get("family") and k["cid"] != pid])
        seat_fort = self.seat.get("fort_id") or ""
        if seat_fort:
            try:
                from db.roster import fort_roster
                for r in fort_roster(conn, seat_fort, deep=True):
                    if r.get("id"):
                        household.add(r["id"])
            except Exception:
                pass
            try:
                from db import knights as _kn_mod
                _kn_mod._ensure_home_col(conn)
                homes = _kn_mod.seat_homes(conn, seat_fort)
                if homes:
                    for (cid,) in _rows(
                        conn,
                        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND c.home_id IN $h RETURN c.id",
                        {"h": homes},
                    ):
                        if cid:
                            household.add(cid)
            except Exception:
                pass
        household_ids = list(household)
        if not household_ids:
            return out
        # ONLY PEOPLE HE CAN PUT A NAME TO (Living Towns review, 2026-11-09). The household is
        # every soul under his roof and every knight's home, and the calendar named the bride
        # and groom of each of their weddings, met or not. He himself and his close kin are
        # always known to him; anyone else must be a soul he can name (name_knowledge, the
        # dossier's own rule). A wedding with nobody he knows is not in his calendar; one with
        # a stranger marrying someone he knows names only the one he knows.
        close = set([pid] + [k["cid"] for k in self.kin if k.get("family")])
        try:
            from db import name_knowledge as _nk_cal
            _named = _nk_cal.named_set(conn, pid)
        except Exception:
            _named = None
        def _known(c):
            return c in close or _named is None or c in _named
        try:
            for aid, anm, ag, bid, bnm, bg, wd in _rows(
                    conn,
                    "MATCH (a:Character)-[r:BETROTHED_TO]->(b:Character) "
                    "WHERE (a.id IN $ids OR b.id IN $ids) "
                    "AND coalesce(a.is_dead, false) = false "
                    "AND coalesce(b.is_dead, false) = false "
                    "AND r.wed_day IS NOT NULL "
                    "RETURN a.id, a.name, a.gender, b.id, b.name, b.gender, "
                    "r.wed_day ORDER BY r.wed_day, a.id, b.id",
                    {"ids": household_ids}):
                if aid == bid:
                    continue
                pair_key = tuple(sorted((aid, bid)))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                try:
                    wdate = _as_date(wd)
                except Exception:
                    continue
                if wdate < self.today:
                    continue
                aname = anm or _name_of(conn, aid) or "someone"
                bname = bnm or _name_of(conn, bid) or "someone"
                if bg == "Male" and ag != "Male":
                    groom_id, groom_name = bid, bname
                    bride_id, bride_name = aid, aname
                else:
                    groom_id, groom_name = aid, aname
                    bride_id, bride_name = bid, bname
                pair = [(c, n) for c, n in ((groom_id, groom_name), (bride_id, bride_name))
                        if _known(c)]
                if not pair:
                    continue
                if len(pair) == 2:
                    title = "The wedding of " + " and ".join(n for _c, n in pair)
                elif pair[0][0] == groom_id:
                    title = f"The wedding of {pair[0][1]} and his bride"
                else:
                    title = f"The wedding of {pair[0][1]} and her groom"
                who = [{"cid": c, "name": n} for c, n in pair]
                out.append((wdate.toordinal(), title, who))
        except Exception:
            pass
        return out

    # -- minted nodes ----------------------------------------------------
    def nodes_for(self, ordinal):
        """Sittings and appointments minted for this day, as dicts."""
        if ordinal in self._nodes:
            return self._nodes[ordinal]
        lo, hi = ordinal * 1440, ordinal * 1440 + 1440
        out = []
        seat_fort = self.seat.get("fort_id") or ""
        seat_county = self.seat.get("county_id") or ""
        try:
            for (eid, typ, state, desc, rid, rname, fort, absm, dur, det,
                 subj) in _rows(
                    self.conn,
                    "MATCH (e:EventNode) WHERE e.abs_minute >= $lo AND "
                    "e.abs_minute < $hi AND e.type IN "
                    "['council_sitting', 'moot_sitting', 'shire_sitting', "
                    "'appointment', 'knighting', 'swearing', 'coronation', "
                    "'tournament', 'grand_hunt'] "
                    "RETURN e.id, e.type, e.state, "
                    "e.description, e.room_id, e.room_name, e.fort_id, "
                    "e.abs_minute, e.duration_min, e.detail, e.subject_id "
                    "ORDER BY e.abs_minute, e.id",
                    {"lo": lo, "hi": hi}):
                det_ = _jload(det)
                # only THIS lord's: his seat's council / moot, his county's
                # shire, his own appointments (never another keep's sitting)
                if typ in ("council_sitting", "moot_sitting"):
                    if not seat_fort or (fort or "") != seat_fort:
                        continue
                elif typ == "shire_sitting":
                    if not seat_county or det_.get("county_id") != seat_county:
                        continue
                elif typ in ("appointment", "knighting", "swearing", "coronation"):
                    if (subj or "") != self.pid and not (typ == "coronation" and det_.get("invited_player") == self.pid):
                        continue
                elif typ in ("tournament", "grand_hunt"):
                    if self.pid not in ((subj or ""), str(det_.get("host_cid") or ""), str(det_.get("invited_player") or "")) and self.pid not in (set(det_.get("invitees") or ()) | set(det_.get("guests") or ())): continue
                out.append({"id": eid, "type": typ, "state": state or "",
                            "desc": desc or "", "room_id": rid or "",
                            "room_name": rname or "", "fort_id": fort or "",
                            "abs": int(absm or 0), "dur": int(dur or 0),
                            "detail": det_, "subject": subj or ""})
        except Exception:
            out = []
        self._nodes[ordinal] = out
        return out


def _appt_who(ctx, node):
    """The invitees of an appointment with the answer gate: an answer shows
    only once its word has reached the lord (word_at, an absolute minute -
    scalar for the whole party or {cid: minute}); until then 'sent'."""
    det = node["detail"]
    answers = det.get("answers") or {}
    lines = det.get("answer_lines") or {}
    word_at = det.get("word_at")
    who = []
    for cid in (det.get("invitees") or []):
        w = word_at.get(cid) if isinstance(word_at, dict) else word_at
        arrived = False
        try:
            arrived = (w is not None and int(w) <= ctx.now_abs
                       and cid in answers)
        except (TypeError, ValueError):
            arrived = False
        row = {"cid": cid, "name": _name_of(ctx.conn, cid),
               "answer": (answers.get(cid) if arrived else "sent")}
        if arrived and isinstance(lines, dict) and lines.get(cid):
            row["line"] = lines[cid]
        who.append(row)
    return who


def _appt_entry(ctx, node):
    det = node["detail"]
    venue = det.get("venue") if isinstance(det.get("venue"), dict) else {}
    v_nm, v_city = venue.get("structure_name") or node["room_name"] or "Cathedral", venue.get("settlement_name") or ""
    place_lbl = (f"{v_nm} ({v_city})" if (v_city and v_city.lower() not in v_nm.lower()) else v_nm) if (node.get("type") == "coronation" and venue.get("kind") == "cathedral") else (node["room_name"] or None)
    ent = {"kind": "appointment",
           # His own page: the matter in his words, else the place - never
           # the node's third-person description ("The lord's meeting ...").
           "title": (det.get("purpose") or "").strip()
           or (f"A meeting in the {node['room_name']}"
               if node.get("room_name")
               and not node["room_name"].lower().startswith("the ")
               else f"A meeting in {node['room_name']}"
               if node.get("room_name") else "A meeting"),
           "minute": node["abs"] % 1440,
           "until": (node["abs"] + max(0, node["dur"])) % 1440
           if node["dur"] else None,
           "place": place_lbl,
           "place_id": node["room_id"] or None,
           "who": _appt_who(ctx, node), "ref": node["id"], "mine": True,
           "state": node["state"],
           # 'appointment' or 'knighting' (knights epic): the client draws a
           # ceremony from this, never by guessing at the id's prefix.
           "type": node.get("type") or "appointment"}
    if venue.get("kind") == "cathedral":
        ent["venue_kind"] = "cathedral"
    return ent


def _gathering_entry(ctx, node):
    det, typ = node["detail"], node["type"]
    hcid = str(det.get("host_cid") or node["subject"] or "")
    hnm = str(det.get("host_name") or (_name_of(ctx.conn, hcid) if hcid else "") or "")
    mine = (hcid == ctx.pid)
    pl = node["room_name"] or det.get("place") or det.get("fort_name") or ((_one(ctx.conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": node["fort_id"]}) or [None])[0] if node.get("fort_id") else None)
    ttl = (det.get("title") or det.get("purpose") or node["desc"] or ("Grand Hunt" if typ == "grand_hunt" else "Tournament")).strip()
    if not mine and hnm and hnm.lower() not in ttl.lower(): ttl = f"{ttl} ({hnm})"
    ans, who = (det.get("answers") or {}), _appt_who(ctx, node)
    for w in who:
        if w.get("cid") == ctx.pid and ctx.pid in ans: w["answer"] = ans[ctx.pid]
    return {**_mk(typ, ttl, minute=node["abs"] % 1440, until=((node["abs"] + max(0, node["dur"])) % 1440 if node["dur"] else None), place=pl, place_id=node["room_id"] or node["fort_id"] or None, who=who or None, ref=node["id"], mine=mine),
            "date": datetime.date.fromordinal(node["abs"] // 1440).isoformat() if node["abs"] else None, "host": {"cid": hcid, "name": hnm} if (hcid or hnm) else None, "rsvp": str(ans.get(ctx.pid) or det.get("player_rsvp") or det.get("rsvp") or ("host" if mine else "pending")), "state": node["state"], "type": typ}


# ---------------------------------------------------------------------------
# the day's gather
# ---------------------------------------------------------------------------

def _good_words(key):
    """A merchant's good as the player reads it: the catalog's name for the key ('wool_sack' ->
    its name), never the internal key. An unknown key is spoken plain (underscores to spaces)."""
    if not key:
        return ""
    try:
        from db import econ_catalog
        return econ_catalog.good_name(key)
    except Exception:
        pass
    try:
        from db import trade_catalog
        return trade_catalog.good_name(key)
    except Exception:
        return key.replace("_", " ")


def _mk(kind, title, minute=None, until=None, place=None, place_id=None,
        who=None, ref=None, mine=False, matter_id=None):
    e = {"kind": kind, "title": title, "mine": bool(mine)}
    if matter_id:
        e["matter_id"] = matter_id
    if minute is not None:
        e["minute"] = int(minute)
    if until is not None:
        e["until"] = int(until)
    if place:
        e["place"] = place
    if place_id:
        e["place_id"] = place_id
    if who:
        e["who"] = who
    if ref:
        e["ref"] = ref
    return e


def _sitting_entry(ctx, node):
    if node.get("state") == "cancelled":
        return None
    kind = _SITTING_TYPES[node["type"]]
    resolved = node["state"] == "resolved"
    label = {"council": "The council", "moot": "The lord's moot",
             "shire": "The shire"}[kind]
    if kind == "moot":
        label = "The lord's moot"
    title = f"{label} has risen" if resolved else (
        f"{label} sits" if kind != "council" else "The council sits")
    return _mk(kind, title, minute=node["abs"] % 1440,
               until=(node["abs"] + node["dur"]) % 1440 if node["dur"] else None,
               place=node["room_name"], place_id=node["room_id"],
               ref=node["id"], mine=True)


def _entries_for(ctx, d, with_birthdays=True):
    """The Entry list for one day (past / today / future rules applied)."""
    today = ctx.today
    nodes = ctx.nodes_for(d.toordinal())
    out = []

    # ---- PAST: what was HELD, nothing else -------------------------------
    if d < today:
        for n in nodes:
            if n["state"] != "resolved":
                continue
            if n["type"] in ("appointment", "knighting", "swearing", "coronation"): out.append(_appt_entry(ctx, n))
            elif n["type"] in ("tournament", "grand_hunt"): out.append(_gathering_entry(ctx, n))
            elif n["type"] in _SITTING_TYPES:
                out.append(_sitting_entry(ctx, n))
        return _sorted(out)

    # ---- TODAY / FUTURE: the rules ---------------------------------------
    from db import council_session as cs
    from db import finance_model as fm
    from db import justice_model as jm
    from db import church_court as cc
    wd = d.weekday()
    d_ord = d.toordinal()
    minted = {}
    for n in nodes:
        if n["type"] in _SITTING_TYPES:
            minted.setdefault(_SITTING_TYPES[n["type"]], n)

    # council (Mon/Wed 09:00 for 120 min)
    if "council" in minted:
        if se := _sitting_entry(ctx, minted["council"]):
            out.append(se)
    elif wd in cs.COUNCIL_DAYS:
        room = ctx.council_room
        out.append(_mk("council", "The council sits",
                       minute=cs.COUNCIL_HOUR * 60,
                       until=cs.COUNCIL_HOUR * 60 + cs.COUNCIL_DURATION_MIN,
                       place=room[1] if room else None,
                       place_id=room[0] if room else None, mine=True))
    # moot (Fri)
    if "moot" in minted:
        if se := _sitting_entry(ctx, minted["moot"]):
            out.append(se)
    elif jm.is_moot_day(d_ord):
        room = ctx.court_room
        out.append(_mk("moot", "The lord's moot sits",
                       minute=jm.MOOT_HOUR * 60,
                       place=room[1] if room else None,
                       place_id=room[0] if room else None, mine=True))
    # shire (the four quarter days)
    qd = fm.quarter_day_of(d)
    if qd:
        out.append(_mk("quarter_day", qd, mine=False))
    # the towns choose their reeves at Michaelmas (db/reeve_choosing.py): the lord knows his own
    # county's custom, so it is always shown - one line for the county, not one per place
    if (d.month, d.day) == (9, 29) and ctx.seat["county_id"]:
        out.append(_mk("custom", "Michaelmas: the towns choose their reeves", mine=False))
    if "shire" in minted:
        if se := _sitting_entry(ctx, minted["shire"]):
            out.append(se)
    elif jm.is_shire_day(d_ord):
        out.append(_mk("shire", "The shire court sits",
                       minute=jm.SHIRE_HOUR * 60, mine=True))
    # church court (Sunday, where the county keeps a head)
    if ctx.church_court and cc.is_church_day(d_ord):
        _ctitle = (f"The court of the faith sits at {ctx.church_place}"
                   if ctx.church_place else "The court of the faith sits")
        out.append(_mk("church_court", _ctitle,
                       minute=cc.CHURCH_COURT_HOUR * 60,
                       place=ctx.church_place or None,
                       place_id=ctx.church_place_id, mine=False))
    # account day (the 1st)
    if fm.is_account_day(d):
        out.append(_mk("account_day", _cap(fm.account_title(d)), mine=True))
    # market day at the seat town
    if ctx.market_sid:
        try:
            from db.schedule_model import _is_market_day
            if _is_market_day(ctx.market_sid, d):
                out.append(_mk("market", f"Market day in {ctx.market_name}"
                               if ctx.market_name else "Market day",
                               place=ctx.market_name or None,
                               place_id=ctx.market_sid, mine=False))
        except Exception:
            pass
    # the lord's own towns: the yearly FAIR (three days, on the calendar from the start of the year)
    # and a FEAST of the town's faith (the office, the procession and the ale on the green)
    for _t_sid, _t_name in ctx.own_towns:
        try:
            from db import holy_day as _hd_cal
            from db import town_fair as _tf_cal
            _fi = _tf_cal.fair_index(ctx.conn, _t_sid, d)
            if _fi is not None:
                out.append(_mk("custom", f"The fair at {_t_name} (day {_fi + 1} of {_tf_cal.FAIR_DAYS})",
                               minute=_tf_cal.FAIR_OPEN_MIN, until=_tf_cal.FAIR_CLOSE_MIN,
                               place=_t_name, place_id=_t_sid, mine=False))
            _dk = _tf_cal.day_kind(ctx.conn, _t_sid, d)
            if _dk["feast"]:
                if (_dk["feast"].get("feast") or {}).get("secular"):
                    out.append(_mk("feast",
                                   f"{_dk['feast']['feast']['name']} at {_t_name}: an ale on the green",
                                   minute=_tf_cal.GREEN_FROM_HOUR * 60,
                                   until=_tf_cal.GREEN_TO_HOUR * 60,
                                   place=_t_name, place_id=_t_sid, mine=False))
                else:
                    _ps, _pe = _tf_cal.procession_span(_dk["feast"])
                    out.append(_mk("feast",
                                   f"{_dk['feast']['feast']['name']} at {_t_name}: the office at "
                                   f"{_dk['feast']['hour']:02d}:00, the procession at {_ps // 60:02d}:00, "
                                   f"an ale on the green",
                                   minute=_ps, until=_pe, place=_t_name, place_id=_t_sid, mine=False))
        except Exception:
            pass
    # the manor courts of the villages of the lord's own county (db/village_life.py): a custom, one
    # line per village on its court day
    if ctx.own_villages:
        try:
            from db import village_life as _vl_cal
            for _t, _m0, _m1, _pl, _pid in _vl_cal.calendar_lines(ctx.conn, ctx.own_villages, d):
                out.append(_mk("custom", _t, minute=_m0, until=_m1, place=_pl, place_id=_pid, mine=False))
        except Exception:
            pass
    # the day of rest at the seat town (a list entry: the weekly round is no month mark)
    if ctx.rest_day and ctx.rest_day["weekday"] == wd:
        at = ctx.market_name or "the town"
        if ctx.rest_day["rest"] == "full":
            title = f"The day of rest at {at}: the shops shut"
        else:
            title = f"The day of rest at {at} (the office at {ctx.rest_day['hour']:02d}:00)"
        out.append(_mk("rest_day", title, place=ctx.market_name or None,
                       place_id=ctx.market_sid, mine=False))
    # feasts: New Year's Day (secular), plus the open faith and the county faith, never the secret
    seen = set()
    try:
        from db import holy_day as _hd_ny
        if _hd_ny.is_new_year(d):
            seen.add(_hd_ny.NEW_YEAR_FEAST["key"])
            out.append(_mk("feast", _hd_ny.NEW_YEAR_FEAST["name"], mine=True))
    except Exception:
        pass
    for fid in ctx.faiths:
        try:
            for f in rcal.feasts_for(fid, d):
                if f["key"] in seen:
                    continue
                seen.add(f["key"])
                out.append(_mk("feast", f["name"],
                               mine=(fid == ctx.open_faith)))
        except Exception:
            pass
    # the weekly office of the lord's faith
    if ctx.open_faith:
        try:
            slot = rcal.service_slot(ctx.open_faith)
            if slot and slot[0] == wd:
                out.append(_mk("service", "The chaplain's office",
                               minute=slot[1] * 60,
                               place=ctx.chapel[1] if ctx.chapel else None,
                               place_id=ctx.chapel[0] if ctx.chapel else None,
                               mine=True))
        except Exception:
            pass
    # birthdays of living souls in a relationship with the lord
    if with_birthdays:
        for k in ctx.kin:
            dob = k["dob"]
            if not dob or (dob.month, dob.day) != (d.month, d.day):
                continue
            age = d.year - dob.year
            if k["word"] == "self":
                title = f"Your birthday - you turn {age}"
            else:
                title = f"{k['name']}'s birthday ({k['word']}, turns {age})"
            out.append(_mk("birthday", title,
                           who=[{"cid": k["cid"], "name": k["name"]}],
                           mine=True))
    # the reeves' word (B9): a merchant staying in one of his towns; his works' expected finish (a
    # stalled one is told on today, with no date); a matter he put off to this day
    for a_ord, z_ord, sid, tname, good in ctx.merchants:
        if d_ord in (a_ord, z_ord):
            what = f"A merchant with {good}" if good else "A merchant"
            leaving = d_ord == z_ord and z_ord != a_ord
            out.append(_mk("merchant", f"{what} {'leaves' if leaving else 'arrives at'} {tname}",
                           place=tname, place_id=sid, mine=False))
    for cname, wname, fin in ctx.works:
        if fin is None and d == today:
            out.append(_mk("work", f"The {wname} at {cname} stands stalled (an instalment unpaid)",
                           mine=False))
        elif fin == d_ord:
            out.append(_mk("work", f"The {wname} at {cname}: expected finished", mine=False))
    for mid, line in ctx.promised_on(d_ord):
        out.append(_mk("promised", f"You said you would hear {line}", mine=True, matter_id=mid))
    # deadlines
    for dl_ord, title, who in ctx.deadlines:
        if dl_ord == d_ord:
            out.append(_mk("deadline", title, who=who or None, mine=True))
    # upcoming weddings
    for wed_ord, title, who in ctx.weddings:
        if wed_ord == d_ord:
            out.append(_mk("wedding", title, who=who or None, mine=True))
    # PUBLIC JUSTICE (Living Towns P6, db/public_justice.py): the stocks, a flogging, a hanging
    # set on a town's green - shown once the lord knows of it (he doomed it, he was told, or he
    # stood there)
    try:
        from db import public_justice as _pj
        for minute, title, place, place_id, who in _pj.calendar_entries(ctx.conn, ctx.pid, d_ord):
            out.append(_mk("justice", title, minute=minute, place=place, place_id=place_id,
                           who=who, mine=False))
    except Exception:
        pass
    # the rites of the towns he has been asked to (a wedding, a baptism, a burying): his letter read
    for r in ctx.rites:
        if r["ord"] == d_ord:
            out.append(_mk("rite", r["title"], minute=r["minute"], until=r["until"],
                           place=r.get("place"), place_id=r.get("place_id"),
                           who=r.get("who") or None, ref=r.get("ref"), mine=True))
    # the lord's own journey
    j = _own_journey(ctx)
    if j and j["arrive_ord"] == d_ord:
        out.append(_mk("journey", j["title"], minute=j["arrive_min"],
                       place=j["to_name"] or None, place_id=j["to"] or None,
                       mine=True))
    # visits: a guest to arrive, to be housed, to leave (fog is visits.mine's)
    for v, phase in ctx.visits.get(d_ord, ()):
        out.append(_visit_entry(v, phase))
    # the leaving day: when he must set out as a guest (one estimate per visit)
    for v in _setout_visits(ctx):
        e = _setout_entry(ctx, v, d_ord)
        if e:
            out.append(e)
    # the lord's appointments (any live state; a resolved one on today too)
    for n in nodes:
        if n["type"] in ("tournament", "grand_hunt") and (n["state"] in _APPT_LIVE or (d == today and n["state"] == "resolved")):
            out.append(_gathering_entry(ctx, n)); continue
        if n["type"] not in ("appointment", "knighting", "swearing", "coronation"):
            continue
        if n["state"] in _APPT_LIVE or (d == today and n["state"] == "resolved"):
            out.append(_appt_entry(ctx, n))
    return _sorted(out)


def _visit_entry(v, phase):
    name = v.get("name") or "someone"
    host_me = v.get("role") == "host"       # he is the host: the other is his guest
    mid = ""
    if v.get("state") == "proposed":
        if v.get("awaiting") == "my_answer":
            mid = f"visit:{v['id']}"
            t = (f"{name} asks to come to your keep - not yet answered" if host_me
                 else f"{name} bids you come - not yet answered")
        else:
            t = (f"{name} is asked to come to your keep - not yet agreed" if host_me
                 else f"You ask to come to {name}'s keep - not yet agreed")
    elif phase == "arrive":
        t = f"{name} is to arrive" if host_me else f"You are to arrive at {name}'s keep"
    elif phase == "depart":
        t = f"{name} is to leave" if host_me else f"You are to leave {name}'s keep"
    else:
        t = f"{name} is your guest" if host_me else f"You are {name}'s guest"
    return _mk("visit", t, who=[{"cid": v["cid"], "name": name}], ref=v["id"],
               mine=True, matter_id=mid or None)


_SETOUT_STEP = 15          # minutes: the latest set-out hour is found in these steps


def _setout_visits(ctx):
    seen, out = set(), []
    for lst in ctx.visits.values():
        for v, _phase in lst:
            if v["id"] in ctx.setouts and v["id"] not in seen:
                seen.add(v["id"])
                out.append(v)
    return out


def _setout_plan(ctx, v):
    """The latest (day, minute) the lord can leave and still ride into the
    host's keep by dusk of the visit's arrive_day: the SAME estimator the
    travel UI uses (travel_api._build_plan): the route engine's mounted route,
    travel_model.build_itinerary(horse) cut into day legs, and
    travel_model.eta_wall_minutes for the wall-clock arrival. His own party
    and mount are not known ahead, so it is the lone rider on a horse."""
    from db import guests as g, travel_model as tm, visits as vs, word
    conn = ctx.conn
    arrive = int(v["arrive_day"])
    host_fort = vs.host_fort_of(conn, v["cid"])
    src = None
    try:
        here = word.lord_place(conn, ctx.pid) or word.seat_of(conn, ctx.pid)
        src = g._normalize_fort(conn, here) if here else None
    except Exception:
        src = None
    src = src or ctx.seat.get("fort_id") or ""
    if not src or not host_fort:
        return {"road": False}
    if src == host_fort:
        return {"road": True, "here": True}
    eng = None
    try:
        import travel_api
        eng = getattr(travel_api, "_engine", None)
    except Exception:
        eng = None
    if eng is None:
        try:
            from db import noble_travel as _nt
            eng = getattr(_nt, "_engine", None)
        except Exception:
            eng = None
    if eng is None:
        eng = g._ensure_noble_travel(conn)
    if eng is None:
        return {"road": False}
    route = eng.get_route_between(src, host_fort, mode=tm.ROUTE_MODE["horse"],
                                  prefer="fastest")
    if not route or not route.get("success", True) \
            or (route.get("total_time_minutes") or 0) <= 0:
        return {"road": False}
    target = arrive * 1440 + tm.DUSK_MINUTE

    def eta(dep):
        it = tm.build_itinerary(eng, route, "horse", dep)
        if it is None:                       # a short ride: a walk, no day legs
            return 1, int(max(5, round(route.get("total_time_minutes", 0))))
        return max(1, len(it["legs"])), tm.eta_wall_minutes(it["legs"], dep)

    n0, _w = eta(tm.WAKE_MINUTE)
    best = None
    for days_back in (n0 - 1, n0, n0 + 1):
        day = arrive - days_back
        dep = tm.DUSK_MINUTE - _SETOUT_STEP
        while dep >= tm.WAKE_MINUTE:
            n, wall = eta(dep)
            if day * 1440 + dep + wall <= target:
                best = (day, dep)
                break
            dep -= _SETOUT_STEP
        if best:
            break
    if not best:
        best = (arrive - n0, tm.WAKE_MINUTE)
    day, dep = best
    today = ctx.today.toordinal()
    late = day * 1440 + dep < ctx.now_abs      # a past hour does not move: he is late
    return {"road": True, "set_day": day, "set_min": dep, "late": late,
            "ord": today if late else day,
            "minute": ctx.minute if late else dep, "legs": n0}


def _hour_words(m):
    h, mm = divmod(int(m) % 1440, 60)
    h12 = h % 12 or 12
    part = "in the morning" if h < 12 else ("in the afternoon" if h < 18 else "in the evening")
    return f"{h12}:{mm:02d} {part}" if mm else f"{h12} o'clock {part}"


def _setout_entry(ctx, v, d_ord):
    pl = ctx.setouts.get(v["id"]) or {}
    if pl.get("here"):
        return None
    name = v.get("name") or "someone"
    arrive = int(v["arrive_day"])
    who = [{"cid": v["cid"], "name": name}]
    if not pl.get("road"):
        # no road: say so once, on the arrive day, as an all-day chip
        if d_ord != arrive:
            return None
        return _mk("visit", f"No road to {name}'s keep can be found",
                   who=who, ref=v["id"], mine=True)
    if pl["ord"] != d_ord:
        return None
    on = long_date(datetime.date.fromordinal(arrive))
    pending = "" if v.get("state") == "agreed" else " - not yet agreed"
    if pl["late"]:
        t = (f"You should have set out for {name}'s keep by "
             f"{_hour_words(pl['set_min'])} to arrive on {on} - you will be "
             f"late{pending}")
    else:
        t = (f"Set out for {name}'s keep - leave by {_hour_words(pl['minute'])} "
             f"to arrive on {on}{pending}")
    return _mk("visit", t, minute=pl["minute"], who=who, ref=v["id"], mine=True)


def _cap(s):
    return s[:1].upper() + s[1:] if s else s


def _sorted(entries):
    return sorted(entries, key=lambda e: (e.get("minute", -1), e["kind"],
                                          e["title"]))


def _hidden_ids(ctx):
    if not hasattr(ctx, "_hidden_ids"):
        from db import sites
        ctx._hidden_ids = sites.hidden_ids(ctx.conn)
    return ctx._hidden_ids


def _is_hidden_loc(conn, loc_id, hidden, walk=False) -> bool:
    if not hidden or not loc_id:
        return False
    s = str(loc_id)
    if s in hidden:
        return True
    if s.endswith("_scene") and s[:-len("_scene")] in hidden:
        return True
    if s.endswith("_wild") and s[:-len("_wild")] in hidden:
        return True
    if not walk or conn is None:
        return False
    cur = s
    for _hop in range(4):
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                        "(l:LocationNode {id: $id}) RETURN p.id "
                        "ORDER BY p.id", {"id": cur})
        cur = str(up[0]) if up and up[0] else ""
        if not cur:
            break
        if cur in hidden:
            return True
    return False


def _journey_touches_hidden(conn, j, hidden) -> bool:
    if not hidden or not j:
        return False
    if (_is_hidden_loc(conn, j.get("to"), hidden, walk=True)
            or _is_hidden_loc(conn, j.get("from"), hidden, walk=True)
            or _is_hidden_loc(conn, j.get("via"), hidden, walk=True)):
        return True
    for leg in (j.get("itinerary") or []):
        st = leg.get("stop") or {}
        if _is_hidden_loc(conn, st.get("poi_id"), hidden, walk=True):
            return True
        for pair in (leg.get("edges") or []):
            if any(_is_hidden_loc(conn, nid, hidden, walk=False) for nid in (pair or ())):
                return True
    for t in (j.get("tolls") or []):
        if _is_hidden_loc(conn, (t or {}).get("id"), hidden, walk=False):
            return True
    return False


def _own_journey(ctx):
    """The lord's OWN road journey (rider_fog always shows the lord's own row;
    every other rider is masked and is not read here). Cached on the ctx."""
    if hasattr(ctx, "_journey"):
        return ctx._journey
    ctx._journey = None
    try:
        row = _one(ctx.conn, "MATCH (g:GameState) RETURN g.journeys")
        js = json.loads(row[0]) if row and row[0] else []
        for j in js:
            if not j.get("is_player"):
                continue
            hidden = _hidden_ids(ctx)
            if hidden and _journey_touches_hidden(ctx.conn, j, hidden):
                break
            left = max(0, int(j.get("minutes_total") or 0)
                       - int(float(j.get("minutes_done") or 0)))
            arrive = ctx.now_abs + left
            to_id = j.get("to") or ""
            nm = _one(ctx.conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                      {"id": to_id}) if to_id else None
            to_name = (nm[0] if nm else "") or ""
            ctx._journey = {
                "arrive_ord": arrive // 1440, "arrive_min": arrive % 1440,
                "to": to_id, "to_name": to_name,
                "title": (f"You reach {to_name}" if to_name
                          else "Your journey ends")}
            break
    except Exception:
        ctx._journey = None
    return ctx._journey


# ---------------------------------------------------------------------------
# the two payloads
# ---------------------------------------------------------------------------

def _player_id(conn, player_id):
    if player_id:
        return player_id
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else ""


def month_view(conn, player_id, from_date=None, days=DEFAULT_DAYS):
    """The /api/calendar payload."""
    pid = _player_id(conn, player_id)
    ctx = _Ctx(conn, pid)
    start = _as_date(from_date) if from_date else ctx.today
    try:
        n = int(days)
    except (TypeError, ValueError):
        n = DEFAULT_DAYS
    n = max(1, min(MAX_DAYS, n))
    out_days = []
    for i in range(n):
        d = start + datetime.timedelta(days=i)
        out_days.append({"iso": d.isoformat(), "weekday": d.weekday(),
                         "entries": _entries_for(ctx, d)})
    return {"today": {"iso": ctx.today.isoformat(),
                      "weekday": ctx.today.weekday(),
                      "minute": ctx.minute, "long": long_date(ctx.today)},
            "days": out_days}


def _row(kind, title, minute, until=None, place=None, place_id=None):
    r = {"minute": int(minute), "kind": kind, "title": title}
    if until is not None:
        r["until"] = int(until)
    if place:
        r["place"] = place
    if place_id:
        r["place_id"] = place_id
    return r


def day_view(conn, player_id, date=None):
    """The /api/calendar/day payload: the day's order at the lord's seat."""
    from db import schedule_model as sm
    import world_clock as wc
    pid = _player_id(conn, player_id)
    ctx = _Ctx(conn, pid)
    d = _as_date(date) if date else ctx.today
    st = wc.sun_times(d)
    rise, bed = wc.rising(d), wc.bedtime(d)
    sun = {"rising": int(rise), "bedtime": int(bed),
           "sunrise": int(st["sunrise"]), "sunset": int(st["sunset"])}
    rows = []

    if d >= ctx.today:
        hall = ctx.hall
        hp, hid = (hall[1], hall[0]) if hall else (None, None)
        rows.append(_row("rising", "The household rises", rise))
        rows.append(_row("court", "Morning court", 8 * 60, 12 * 60, hp, hid))
        # council / moot / shire / church court / account come from the same
        # gather the month view uses, so the two views cannot disagree
        for e in _entries_for(ctx, d, with_birthdays=False):
            if e["kind"] in ("council", "moot", "shire", "church_court", "service", "appointment", "justice", "rite", "feast", "custom", "tournament", "grand_hunt") and "minute" in e:
                title = e["title"]
                rows.append(_row(e["kind"], title, e["minute"], e.get("until"),
                                 e.get("place"), e.get("place_id")))
                if e["kind"] == "appointment":
                    rows[-1]["ref"] = e.get("ref")
                    rows[-1]["who"] = e.get("who")
            elif e["kind"] == "market":
                rows.append(_row("market", e["title"], 8 * 60, 15 * 60,
                                 e.get("place"), e.get("place_id")))
        for hour, label in sorted(sm.CASTLE_MEAL_HOURS.items()):
            rows.append(_row("meal", label, hour * 60, (hour + 1) * 60, hp, hid))
        for hour, _label in sorted(sm.CASTLE_SECOND_SITTING.items()):
            # The schedule's own labels ("Dining after service") are a
            # servant's activity line; on the lord's page it is the sitting.
            title = ("The servers dine, after the board" if hour < 14
                     else "The servers sup, after the board")
            rows.append(_row("meal", title, hour * 60, (hour + 1) * 60,
                             hp, hid))
        rows.append(_row("bedtime", "The household goes abed; the doors are "
                                    "barred", bed))
    else:
        # a past day: only what was HELD
        for e in _entries_for(ctx, d, with_birthdays=False):
            if "minute" in e:
                rows.append(_row(e["kind"], e["title"], e["minute"],
                                 e.get("until"), e.get("place"),
                                 e.get("place_id")))
    rows.sort(key=lambda r: (r["minute"], r["kind"], r["title"]))
    return {"iso": d.isoformat(), "weekday": d.weekday(), "sun": sun,
            "seat": {"fort_id": ctx.seat["fort_id"],
                     "name": ctx.seat["fort_name"]},
            "rows": rows}
