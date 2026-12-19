"""
officer_missions.py — the council's officers on the lord's matters
(Military options, plan section 5; Realm Statecraft wave 2, plan section 2.2
with Argon's F5-F7).

The chancellor's seven-day audit (finance_audit.start_audit / resolve_audits)
generalised into one engine: the lord sets an officer on a long matter, the
matter costs coin each month while it runs, and on its due day a KEYED die —
a CONTEST (below) — decides how it ends.

State, in finance_state["missions"] (finance_engine._load_state/_save_state,
the same one-writer discipline the audit uses):

    {"id", "kind", "officer_cid", "owner_pid", "title_id", "target_tid",
     "started_day", "due_day", "cost_month",
     "state": running | recalling                      (active)
              done | failed | discovered | caught | cancelled | recalled |
              moot (settled),
     "result",
     # the travelling kinds (embassy, spy_on_realm) add:
     "travel": true, "target_cid", "home_fort", "dest_fort", "road_days",
     "work_days", "arrive_day", "home_day", "physical", "recall_inst",
     "ai": bool}

Kinds are a TABLE (MISSION_KINDS): a new kind is a row.

  fabricate_claim  chancellor  90d  120d/mo  p .45   -> CLAIM_ON 'fabricated'
  forge_pretext    spymaster   45d  150d/mo  p .55   -> CLAIM_ON 'forged'
                               (+ a separate 0.25 discovery roll at due)
  sanctify_cause   chaplain    60d   60d/mo  p .50   -> CLAIM_ON 'holy'
                               (needs the lord's faith at fervor >= 40)
  embassy          chancellor  road+10-20d+road  90d/mo  p .55
                               -> their opinion +10..+20, their realm KNOWN
                                  two years, the ruler's skills learned, and
                                  the OFFICIAL trade picture in words (gluts,
                                  lacks, what the towns crave, the barns' band:
                                  realm_knowledge.trade_picture; scarcity v2.8)
  spy_on_realm     spymaster   road+12-20d+road 120d/mo  p .55
                               (+ a 0.20 discovery roll: CAUGHT at their court)
                               -> a dated report of their figures - stores in
                                  months, the prices of its short and craved
                                  goods, its debt status - and ONE SECRET of the
                                  ruler or his court that the lord did not know
                                  (m["secret"]; scarcity v2.8)

  convert_county   chaplain   road+14-28d+road  60d/mo  p .40  (conversion V2; db/conversion_missions.py)
  convert_court    chaplain   road+14-28d+road  60d/mo  p .35
                               -> a share of a county's commoners, or a ruler's house (and, rarely,
                                  the ruler), take the lord's faith; captured as a 'heretic'

("d" is pence, the book's unit.)

THE CONTEST (CONTEST below, one table). p = base_p (+ the learned-trait and
prior-failure terms of mission_p, unchanged) + (officer skill - counterpart
skill) / SKILL_DIV + the target ruler's regard of the lord, each term where it
applies + the officer's own regard of the lord. A spymaster who despises his
lord (opinion < BETRAY_OPINION) may get himself caught on purpose (a keyed
betrayal). The window shows the odds as WORDS (odds_word).

WHERE IT RUNS (Argon F5). Every mission resolves in daily_step at its due day
— finance_sweep.daily, post-commit, after the month's _run_month — and every
graph or letter write of a result happens there or later. month_step stays the
waterfall charge only.

AN OFFICER AWAY IS AWAY (F6). A travelling mission puts the player's officer
on a real mounted road (noble_travel.start_errand) and in a guest stay at
their court tagged with the mission id; he is in noble_travel.away_cids, so he
does not sit at council. The road-less fallback (and every AI-to-AI mission,
which nobody sees) keeps the time by days alone. Recall is by POST:
cancel_mission seals a `mission_recall` instrument (instant only while he is
still in the lord's county); the mission stops rolling (state 'recalling'),
and on the rider's arrival daily_step turns him for home. No refund.

A CAUGHT OFFICER (F7) is dungeon.capture'd at their court; dungeon._liege_of
falls back to the realm he serves, so the captor's ransom_demand comes to the
lord by courier with its answer chips.

THE AI (OPEN_ITEMS:16) sends missions through the same door — a monthly pass
inside daily_step, behind a monotonic month key: by temperament and seat
skill, at most AI_MONTH_CAP started world-wide a month, one per councillor.
At the player's court a weekly watch may take a foreign spy into his cells.

daily_step MUTATES the state it is handed and the caller saves it. Each
mission is set to its terminal state FIRST and its side effects follow, each
guarded, so a failing side effect never leaves it to roll twice.
"""
import contextlib
import datetime
import json
import threading
import zlib

from db import pass_memo

TIDINGS_KEEP = 6
CLAIM_YEARS_DAYS = 3650             # a claim lives ten years
FINISHED_KEEP = 60                  # settled missions kept (failed ones feed
                                    # the +0.10 per prior failed term)
P_MIN, P_MAX = 0.05, 0.95
TRAIT_BONUS = 0.15
# traits.json visible_personality: the intellect axis (lowercased tokens).
LEARNED_TRAITS = ("genius", "intelligent")
PRIOR_FAIL_BONUS = 0.10
DISCOVERY_P = 0.25
DISCOVERY_OPINION = -30
SANCTIFY_FERVOR_MIN = 40

SKILL_DIV = 40.0                    # (officer - counterpart) / 40
DISC_SKILL_DIV = 80.0               # discovery moves half as fast
BETRAY_OPINION = -40
BETRAY_P = 0.5
EMBASSY_OPINION = (10, 20)
EMBASSY_KNOWN_DAYS = 730            # two years
CAUGHT_OPINION = -20
CAUGHT_REASON = "spy"
AI_MONTH_CAP = 2                    # AI missions started world-wide a month
AI_RULER_P = 0.05                   # a ruler's monthly chance, by boldness
WATCH_P = 0.25                      # the weekly foreign-spy check, full watch
WATCH_UNWATCHED = 0.4               # ... its strength with no spymaster home
WATCH_MIN, WATCH_MAX = 0.02, 0.8
DUTY_OPINION_CAP = 50               # the chancellor's tick stops here
# investigate_court (C3 part 2): the spymaster sweeps his lord's own court.
INVESTIGATE_DAYS = 90
INVESTIGATE_COST_MONTH = 36         # the informants' coin: month_step, folk-routed
INVESTIGATE_BASE_P = 0.04           # a day's chance, intrigue 10 v 10, secrecy 80, solo leader
INVESTIGATE_SKILL_DIV = 250.0       # (spy intrigue - leader intrigue) / this
INVESTIGATE_MOUTH_BONUS = 0.015     # per plotter beyond the leader
INVESTIGATE_SECRECY_DIV = 2000.0    # (80 - secrecy) / this
INVESTIGATE_TRAIT_BONUS = 0.015     # a Paranoid lord, or a Schemer/Genius/Intelligent spymaster
INVESTIGATE_P_MIN, INVESTIGATE_P_MAX = 0.005, 0.25
INVESTIGATE_NEUTRAL_SKILL = 10      # the window's odds are drawn against this, never a plot
INVESTIGATE_NEUTRAL_BASE = 0.50
AI_HOME_INVESTIGATE_CAP = 6         # sweeps the AI starts a month (apart from AI_MONTH_CAP)
AI_HOME_INVESTIGATE_P = 0.15
HOME_KINDS = ("investigate_court", "look_into", "inquire")   # worked at home: he never leaves the keep
HOME_KINDS = HOME_KINDS + ("search",)        # (cases C6b) a chamber search never leaves the keep
ACTIVE = ("running", "recalling")
# CONVERSION (V2): the chaplain's two preaching missions. All their rules live in
# db/conversion_missions.py; this module carries the table rows and the hooks.
CONVERSION_KINDS = ("convert_county", "convert_court")
HERETIC_REASON = "heretic"          # the dungeon cause of a preacher taken at a court

MISSION_KINDS = {
    "fabricate_claim": {
        "role": "chancellor", "days": 90, "cost_month": 120, "base_p": 0.45,
        "claim_kind": "fabricated", "reach": "kin_or_border",
        "label": "fabricate a claim",
    },
    "forge_pretext": {
        "role": "spymaster", "days": 45, "cost_month": 150, "base_p": 0.55,
        "claim_kind": "forged", "reach": "within_2", "discovery_p": DISCOVERY_P,
        "label": "forge a pretext",
    },
    "sanctify_cause": {
        "role": "chaplain", "days": 60, "cost_month": 60, "base_p": 0.50,
        "claim_kind": "holy", "reach": "border_other_faith",
        "needs_fervor": SANCTIFY_FERVOR_MIN,
        "label": "sanctify a cause",
    },
    "embassy": {
        "role": "chancellor", "work": (10, 20), "cost_month": 90,
        "base_p": 0.55, "reach": "realm", "travel": True,
        "label": "send an embassy",
    },
    "spy_on_realm": {
        "role": "spymaster", "work": (12, 20), "cost_month": 120,
        "base_p": 0.55, "reach": "realm", "travel": True,
        "discovery_p": 0.20, "label": "spy on a realm",
    },
    "convert_county": {
        "role": "chaplain", "work": (14, 28), "cost_month": 60,
        "base_p": 0.40, "reach": "county", "travel": True,
        "discovery_p": 0.06, "conversion": True,
        "label": "preach to a county",
    },
    "convert_court": {
        "role": "chaplain", "work": (14, 28), "cost_month": 60,
        "base_p": 0.35, "reach": "realm", "travel": True,
        "discovery_p": 0.08, "conversion": True,
        "label": "preach at a court",
    },
    "look_into": {
        "role": "spymaster", "days": (3, 6), "cost_month": 0,
        "base_p": 1.0, "reach": "deed", "travel": False,
        "label": "look into a matter",
    },
    "inquire": {        # any seat (cases C5a): worked at home on one open inquiry
        "role": "any", "days": (3, 6), "cost_month": 0, "base_p": 1.0,
        "reach": "case", "travel": False, "label": "look into a case",
    },
    "search": {         # marshal or spymaster (cases C6b): searches a soul's chamber, one day's work
        "role": "any", "days": (1, 1), "cost_month": 0, "base_p": 1.0,
        "reach": "case", "travel": False, "label": "search a chamber",
    },
    "investigate_court": {
        "role": "spymaster", "days": INVESTIGATE_DAYS,
        "cost_month": INVESTIGATE_COST_MONTH, "base_p": INVESTIGATE_BASE_P,
        "reach": "home", "travel": False,
        "label": "investigate the court",
    },
    "watch": {          # cases C6b: the spymaster follows one soul about the keep, 3 days
        "role": "spymaster", "days": 3, "cost_month": 0, "base_p": 1.0,
        "reach": "soul", "travel": False, "label": "watch a soul",
    },
    "read_letters": {   # cases C6b: a copy of a soul's letters comes to the lord, 5 days
        "role": "spymaster", "days": 5, "cost_month": 0, "base_p": 1.0,
        "reach": "soul", "travel": False, "label": "read a soul's letters",
    },
}
HOME_KINDS = HOME_KINDS + ("watch", "read_letters")      # never leave the keep (cases C6b)
SOUL_KINDS = ("watch", "read_letters")
DOMESTIC_KINDS = ("inspect_county", "inspect_garrison", "border_recon", "circuit_eyre", "pastoral_visitation", "covert_outing")
MISSION_KINDS.update({
    "inspect_county": {"role": "steward", "work": (2, 4), "cost_month": 0, "base_p": 0.85, "reach": "own_county", "travel": True, "public": True, "label": "inspect a county"},
    "inspect_garrison": {"role": "marshal", "work": (2, 4), "cost_month": 0, "base_p": 0.85, "reach": "own_county", "travel": True, "public": True, "label": "inspect a garrison"},
    "border_recon": {"role": "marshal", "work": (2, 4), "cost_month": 0, "base_p": 0.80, "reach": "own_or_border", "travel": True, "public": True, "label": "reconnoitre the border"},
    "circuit_eyre": {"role": "chancellor", "work": (2, 4), "cost_month": 0, "base_p": 0.85, "reach": "own_county", "travel": True, "public": True, "label": "ride the circuit eyre"},
    "pastoral_visitation": {"role": "chaplain", "work": (2, 4), "cost_month": 0, "base_p": 0.85, "reach": "own_county", "travel": True, "public": True, "label": "hold a pastoral visitation"},
    "covert_outing": {"role": "spymaster", "work": (2, 3), "cost_month": 0, "base_p": 0.85, "reach": "own_or_border", "travel": True, "public": False, "label": "go out on business"},
})

# THE CONTEST TABLE. skill: the officer's seat skill; vs: the counterpart's
# seat at the target's court (absent -> the ruler does it himself); terms:
# the target ruler's regard of the lord (score / 100 x weight) on success;
# disc: the same on the discovery roll (trust lowers it). OWN: the officer's
# own regard of the lord, on every kind.
CONTEST = {
    "fabricate_claim": {"skill": "diplomacy", "vs": "chancellor",
                        "terms": {}, "disc": {}},
    "forge_pretext": {"skill": "intrigue", "vs": "spymaster",
                      "terms": {}, "disc": {"trust": -0.10}},
    "sanctify_cause": {"skill": "learning", "vs": "chaplain",
                       "terms": {}, "disc": {}},
    "embassy": {"skill": "diplomacy", "vs": "chancellor",
                "terms": {"opinion": 0.15, "trust": 0.10, "esteem": 0.10,
                          "fear": 0.05, "attraction": 0.05}, "disc": {}},
    "spy_on_realm": {"skill": "intrigue", "vs": "spymaster",
                     "terms": {"trust": 0.05}, "disc": {"trust": -0.10}},
    "look_into": {"skill": "intrigue", "vs": "spymaster",
                  "terms": {}, "disc": {}},
    # conversion: the chaplain's learning against the host chaplain's (or the host
    # ruler's own); the host's regard of the lord. The faith terms (fervour, the
    # two doctrines' stance, a woman preacher at a court that bars her) are added
    # by conversion_missions.contest_extras.
    "convert_county": {"skill": "learning", "vs": "chaplain",
                       "terms": {"opinion": 0.15, "trust": 0.05},
                       "disc": {"trust": -0.10}},
    "convert_court": {"skill": "learning", "vs": "chaplain",
                      "terms": {"opinion": 0.15, "trust": 0.05},
                      "disc": {"trust": -0.10}},
    "investigate_court": {"skill": "intrigue", "vs": "spymaster",
                          "terms": {}, "disc": {}},
    "inspect_county": {"skill": "stewardship", "vs": "steward", "terms": {}, "disc": {}},
    "inspect_garrison": {"skill": "martial", "vs": "marshal", "terms": {}, "disc": {}},
    "border_recon": {"skill": "martial", "vs": "marshal", "terms": {}, "disc": {}},
    "circuit_eyre": {"skill": "diplomacy", "vs": "chancellor", "terms": {}, "disc": {}},
    "pastoral_visitation": {"skill": "learning", "vs": "chaplain", "terms": {}, "disc": {}},
    "covert_outing": {"skill": "intrigue", "vs": "spymaster", "terms": {}, "disc": {}},
}
OWN_TERMS = {"opinion": 0.05, "trust": 0.05}
_REL_TABLE = {"opinion": "OPINION_OF", "trust": "TRUST_OF", "fear": "FEAR_OF",
              "esteem": "ESTEEM_OF", "attraction": "ATTRACTION_TO"}

# The odds as the window shows them (fixed UI words).
ODDS_WORDS = ((0.15, "a forlorn hope"), (0.35, "unlikely"),
              (0.45, "less than even"), (0.55, "an even chance"),
              (0.75, "likely"), (2.0, "all but certain"))

DUTIES = {"chancellor": "keeps the vassals sweet",
          "spymaster": "watches the court",
          "chaplain": "tends the household's faith",
          "steward": "keeps the accounts",
          "marshal": "drills the levies",
          "captain": "keeps the watch and the gate"}
SEATS = ("chancellor", "marshal", "steward", "spymaster", "chaplain", "captain")
BOOK_TARGETS = 40                   # targets listed per matter in the book
BOOK_ODDS = 12                      # ... of which the first carry odds


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def h01(key):
    """The module's keyed die — same discipline as finance_engine.h01."""
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _fe():
    from db import finance_engine      # lazy: the orchestrator imports us
    return finance_engine


def _rows(conn, query, params=None):
    return _fe()._rows(conn, query, params)


def _one(conn, query, params=None):
    return _fe()._one(conn, query, params)


def _traits_of(conn, cid):
    from db import finance_audit
    return finance_audit._traits_of(conn, cid)


def _missions(state):
    return state.setdefault("missions", [])


def _push_tiding(state, line):
    t = state.setdefault("tidings", [])
    t.append(line)
    del t[:-TIDINGS_KEEP]


def _trim(state):
    ms = _missions(state)
    done = [m for m in ms if m.get("state") not in ACTIVE]
    if len(done) > FINISHED_KEEP:
        drop = {m["id"] for m in done[:len(done) - FINISHED_KEEP]}
        ms[:] = [m for m in ms if m["id"] not in drop]


def _title_name(g, tid):
    return g["name"].get(tid) or tid


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def _player_id(conn):
    row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                     "RETURN p.id ORDER BY p.id")
    return row[0] if row else ""


def _name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "") or ""


def _look_into_label(conn, pid, deed_id):
    """bf1107 H-UI-2 (user 11-06: the council book said only 'Look into a matter'): the errand named
    for what it is - 'look into <the deed's kind> touching <the people>'. FOG LAW: the people are
    named only as the LORD may name them (deeds_api.viewer_namer: the true name when he knows it,
    else the stranger descriptor 'a girl'), and the deed is one he started the errand on, so he
    knows it. '' when the deed cannot be read (the caller keeps the plain label)."""
    if not deed_id:
        return ""
    try:
        import deeds_api
        row = _one(conn, "MATCH (d:Deed {id: $d}) RETURN d.kind", {"d": deed_id})
        if not row:
            return ""
        kind = deeds_api.kind_label(row[0] or "").lower()
        # crime-flow A1.8: only the people the lord knows in the deed - the doer as his telling
        # shows it (matters._shown_doers, the Deeds book's rule; tale or true alike) and the
        # wronged - never every INVOLVED_IN role (it named the hidden beneficiary)
        from db import deeds, matters
        ids = []
        try:
            ids = list(matters._shown_doers(conn, pid, deed_id))
            vic = ((deeds.get(conn, deed_id) or {}).get("victim_id") or "")
            if vic and vic != pid and vic not in ids:
                ids.append(vic)
        except Exception as exc:
            print(f"[missions] look_into parties read skipped: {exc}")
        ids = ids[:3]
        nm = deeds_api.viewer_namer(conn, pid)
        names = [str(nm(c) or "").strip() for c in ids]
        names = [n for n in names if n]
        if not names:
            return f"look into {kind}"
        if len(names) == 1:
            who = names[0]
        else:
            who = ", ".join(names[:-1]) + " and " + names[-1]
        return f"look into {kind} touching {who}"
    except Exception as exc:
        print(f"[missions] look_into label skipped: {exc}")
        return ""


def _pron(conn, cid=None, gender=None):
    """bf1107 H-UI-1 (user 11-06 'He is already about another matter' of a woman spymaster):
    {'he', 'his', 'him'} by the officer's sex. `gender` may be handed in (the book already read it);
    an unreadable one falls back to the masculine the strings always had."""
    if gender is None:
        try:
            row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gender, '')",
                       {"c": cid}) if cid else None
            gender = str((row or [""])[0] or "")
        except Exception:
            gender = ""
    if str(gender or "").strip().lower().startswith("f"):
        return {"he": "she", "his": "her", "him": "her"}
    return {"he": "he", "his": "his", "him": "him"}


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not row[0]


# menus-perf P1: while the council book builds its SEATS (every matter's odds ask the same
# officer-of-lord regard and the same skills again and again), these two pure reads are held for the
# block. Thread-local, off (None) everywhere else, cleaned in finally. Only regard and skill: never a
# seat_holder (it may stamp a captain), never anything the book writes.
_BK = threading.local()


@contextlib.contextmanager
def _book_reads():
    prev = getattr(_BK, "m", None)
    _BK.m = {}
    try:
        yield
    finally:
        _BK.m = prev


def rel(conn, a, b, name):
    """a's score of b on one regard axis (0 when no edge). Public since wave 3:
    matches.py and the other instruments read the same regard the same way."""
    if not a or not b:
        return 0
    memo = getattr(_BK, "m", None)
    if memo is not None and name != "esteem":
        key = ("rel", id(conn), a, b, name)
        if key not in memo:
            memo[key] = _rel_read(conn, a, b, name)
        return memo[key]
    return _rel_read(conn, a, b, name)


def _rel_read(conn, a, b, name):
    if not a or not b:
        return 0
    if name == "esteem":
        # envy is HIGH esteem with a hostile heart: every reader here assumes
        # higher = better, so it sees the effective value (esteem-flags S3)
        from db import virtues
        er = virtues.esteem_row(conn, a, b)
        return virtues.esteem_effective(er["score"], er["reproach"])
    table = _REL_TABLE[name]
    row = _one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->"
                     f"(y:Character {{id: $b}}) RETURN r.score",
               {"a": a, "b": b})
    try:
        return int(row[0]) if row and row[0] is not None else 0
    except (TypeError, ValueError):
        return 0


_rel = rel      # the old private name, kept for this module's own callers


def _skill(conn, cid, name):
    if not cid:
        return 0
    memo = getattr(_BK, "m", None)
    if memo is not None:
        key = ("skill", id(conn), cid, name)
        if key not in memo:
            memo[key] = _skill_read(conn, cid, name)
        return memo[key]
    return _skill_read(conn, cid, name)


def _skill_read(conn, cid, name):
    try:
        from db import skills
        return int(skills.skill_of(conn, cid, name) or 0)
    except Exception:
        return 0


def _month_key(day_ord):
    d = datetime.date.fromordinal(int(day_ord))
    return d.year * 12 + d.month


def is_travel(m):
    return bool(m.get("travel") or MISSION_KINDS.get(m.get("kind"), {}).get("travel"))


# ---------------------------------------------------------------------------
# The political graph, read in bulk (a handful of queries; action/daily cadence)
# ---------------------------------------------------------------------------

def _graph(conn):
    g = {"tier": {}, "name": {}, "gold": {}, "liege": {}, "dj": {},
         "loc": {}, "adj": {}, "holder": {}, "faith": {}, "mil": {}}
    for tid, tier, name, gold, mil in _rows(
            conn, "MATCH (t:TitleNode) RETURN t.id, t.tier, t.name, "
                  "coalesce(t.gold, 0), coalesce(t.military_strength, 0)"):
        g["tier"][tid] = tier
        g["name"][tid] = name or tid
        g["gold"][tid] = int(gold or 0)
        g["mil"][tid] = int(mil or 0)
    # A title that won its independence has no liege, even if a de facto
    # edge lingers (lieges._free); two queries, not one per title.
    from db import lieges as lg
    free = lg._free(conn, list(g["tier"]))
    for a, b in _rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->"
                            "(b:TitleNode) RETURN a.id, b.id ORDER BY a.id, b.id"):
        if a not in free:
            g["liege"].setdefault(a, b)
    for a, b in _rows(conn, "MATCH (a:TitleNode)-[:DE_JURE_VASSAL_OF]->"
                            "(b:TitleNode) RETURN a.id, b.id"):
        g["dj"][a] = b
    for t, loc in _rows(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->"
                              "(l:LocationNode) WHERE t.tier = 'Count' "
                              "RETURN t.id, l.id"):
        g["loc"][t] = loc
    for x, y in _rows(conn, "MATCH (x:LocationNode)-[:BORDERS]-"
                            "(y:LocationNode) RETURN x.id, y.id"):
        g["adj"].setdefault(x, set()).add(y)
    for tid, cid in sorted(_rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                  "WHERE coalesce(c.is_dead, false) = false "
                  "RETURN t.id, c.id")):
        g["holder"].setdefault(tid, cid)
    for tid, rid in _rows(conn, "MATCH (t:TitleNode)-[:STATE_RELIGION]->"
                                "(r:ReligionNode) RETURN t.id, r.id"):
        g["faith"][tid] = rid
    return g


_TIER_RANK = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}


def _top_title_of(g, cid):
    """The highest title a soul holds (tier, then id), or ''."""
    best = None
    for tid, h in g["holder"].items():
        if h != cid:
            continue
        key = (-_TIER_RANK.get(g["tier"].get(tid) or "", 0), tid)
        if best is None or key < best[0]:
            best = (key, tid)
    return best[1] if best else ""


def _realm_top(g, tid):
    cur, seen = tid, set()
    while cur in g["liege"] and cur not in seen and len(seen) < 8:
        seen.add(cur)
        cur = g["liege"][cur]
    return cur


def _subtree(g, top):
    """top plus every title that answers to it de facto, sorted."""
    out = {top}
    for t in g["tier"]:
        cur, seen = t, set()
        while cur in g["liege"] and cur not in seen and len(seen) < 6:
            seen.add(cur)
            cur = g["liege"][cur]
            if cur == top:
                out.add(t)
                break
    return sorted(out)


def _held_titles(conn, pid):
    return [r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN t.id ORDER BY t.id", {"p": pid})]


def _lord_faith(conn, g, own_titles, pid):
    for t in own_titles:
        if g["faith"].get(t):
            return g["faith"][t]
    row = _one(conn, "MATCH (c:Character {id: $p})-[:FOLLOWS_RELIGION]->"
                     "(r:ReligionNode) RETURN r.id ORDER BY r.id", {"p": pid})
    return row[0] if row else ""


def _fervor(conn, faith_id):
    row = _one(conn, "MATCH (r:ReligionNode {id: $r}) "
                     "RETURN coalesce(r.fervor, 50)", {"r": faith_id})
    return int(row[0]) if row else 50


def _has_live_claim(conn, pid, tid, claim_kind, day_ord):
    row = _one(conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->"
                     "(t:TitleNode {id: $t}) WHERE cl.kind = $k "
                     "AND (cl.expires_day = 0 OR cl.expires_day >= $d) "
                     "RETURN cl.since_day", {"c": pid, "t": tid,
                                             "k": claim_kind, "d": int(day_ord)})
    return row is not None


def _at_war(conn, g, a_tid, b_tid):
    """Are the realms of these two titles at war with each other?"""
    a, b = _realm_top(g, a_tid), _realm_top(g, b_tid)
    if not a or not b or a == b:
        return False
    if "_war_pairs" not in g:          # read once per graph snapshot
        pairs = set()
        try:
            from db import war_engine as we
            for w in we.active_wars(conn):
                # Realm Statecraft 3.2 (Argon F8): an ally is at war with
                # the foe's whole side - every cross-side pair counts.
                # (loop names must not be a / b: they are the question's
                # realms, read again at the return below)
                for atk in we.side_tops(w, "attacker"):
                    for dfd in we.side_tops(w, "defender"):
                        pairs.add(frozenset((_realm_top(g, atk), _realm_top(g, dfd))))
        except Exception:
            pass
        g["_war_pairs"] = pairs
    return frozenset((a, b)) in g["_war_pairs"]


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------

def _reach(g, own_locs, hops):
    seen, frontier = set(own_locs), set(own_locs)
    for _ in range(hops):
        nxt = set()
        for loc in frontier:
            nxt |= g["adj"].get(loc, set())
        frontier = nxt - seen
        seen |= nxt
    return seen


def _realm_targets(conn, pid, kind, g, state, day=None):
    """[{"id", "name", "ruler"}] — every other living ruler's highest title,
    nearest first. An embassy is not sent to a realm at war with his."""
    mine = _top_title_of(g, pid)
    busy = {m["target_tid"] for m in _missions(state)
            if m.get("state") in ACTIVE and m.get("owner_pid") == pid
            and m.get("kind") == kind}
    rulers = sorted(set(g["holder"].values()))
    out = []
    for cid in rulers:
        if cid == pid:
            continue
        tid = _top_title_of(g, cid)
        if not tid or tid in busy:
            continue
        if (kind == "embassy" or kind in CONVERSION_KINDS) and mine \
                and _at_war(conn, g, mine, tid):
            continue        # a realm at war with his will not hear a preacher either
        out.append({"id": tid, "name": _title_name(g, tid), "ruler": cid,
                    "tier": g["tier"].get(tid) or ""})
    # Nearest first (OPEN_ITEMS L2928): the book's first BOOK_ODDS chips carry
    # odds, so a neighbour or the liege must not sit below distant kings.
    # Distance = border hops from his own counties to the ruler's nearest
    # county; greatness then name break ties (an unreachable realm sorts last).
    # Both ends count a WHOLE de facto realm, not only counties held in
    # person: a Duke or King often holds no Count title himself, and the
    # liege of the player's own county is at hop 0.
    own = {t for t, h in g["holder"].items() if h == pid}
    if mine:
        own |= set(_subtree(g, mine))
    dist, frontier, hop = {}, {g["loc"][t] for t in own if t in g["loc"]}, 0
    while frontier:
        for loc in frontier:
            dist.setdefault(loc, hop)
        hop += 1
        frontier = {n for loc in frontier for n in g["adj"].get(loc, ())
                    if n not in dist}
    near = {}
    for t, loc in g["loc"].items():
        if loc not in dist:
            continue
        cur, seen = t, set()
        while cur and cur not in seen and len(seen) < 7:
            seen.add(cur)
            h = g["holder"].get(cur)
            if h:
                near[h] = min(near.get(h, 10 ** 6), dist[loc])
            cur = g["liege"].get(cur)
    out.sort(key=lambda r: (near.get(r["ruler"], 10 ** 6),
                            -_TIER_RANK.get(r["tier"], 0), r["name"], r["id"]))
    return out


def eligible_targets(conn, pid, kind, title_id=None, day_ord=None, g=None,
                     state=None):
    """[{"id", "name"}] — the titles this ruler could set `kind` on, sorted.
    The claim kinds read the whole subtree of the title named (or of every
    title the ruler holds): a county already claimed in that kind, or already
    the subject of a running mission of that kind, is not offered. The realm
    kinds offer every other ruler's highest title."""
    spec = MISSION_KINDS.get(kind)
    if not spec or spec.get("reach") in ("deed", "soul", "case"):
        return []
    g = g or _graph(conn)
    if state is None:
        state = _fe()._load_state(conn)
    if kind in CONVERSION_KINDS:
        from db import conversion_missions as cm
        return cm.eligible(conn, pid, kind, title_id, g, state, day_ord)
    if spec["reach"] == "realm":
        return _realm_targets(conn, pid, kind, g, state, day_ord)
    if spec["reach"] in ("own_county", "own_or_border"):
        held_c = sorted(t for t in g["loc"] if g["holder"].get(t) == pid) or sorted(t for ht in ([title_id] if title_id else _held_titles(conn, pid)) for t in _subtree(g, ht) if t in g["loc"])
        busy = {m["target_tid"] for m in _missions(state) if m.get("state") in ACTIVE and m.get("owner_pid") == pid and m.get("kind") == kind}
        cands = [t for t in dict.fromkeys(held_c) if t not in busy]
        if spec["reach"] == "own_or_border" and held_c:
            near = _reach(g, {g["loc"][t] for t in held_c}, 1)
            cands += [t for t in sorted(g["loc"]) if t not in held_c and t not in busy and g["loc"][t] in near]
        return [{"id": t, "name": _title_name(g, t)} for t in cands]
    if spec["reach"] == "home":
        # The lord's own court: his highest seal, one sweep at a time.
        top = title_id or _top_title_of(g, pid)
        if not top or any(m.get("owner_pid") == pid and m.get("kind") == kind
                          and m.get("state") in ACTIVE for m in _missions(state)):
            return []
        return [{"id": top, "name": _title_name(g, top)}]
    held = [title_id] if title_id else _held_titles(conn, pid)
    own = set()
    for t in held:
        own.update(_subtree(g, t))
    own_counties = [t for t in own if t in g["loc"]]
    own_locs = {g["loc"][t] for t in own_counties}
    if not own_locs:
        return []
    own_dj = {g["dj"][t] for t in own_counties if t in g["dj"]}
    reach = spec["reach"]
    if reach == "within_2":
        near = _reach(g, own_locs, 2)
    else:
        near = _reach(g, own_locs, 1)
    faith = _lord_faith(conn, g, sorted(own), pid) \
        if reach == "border_other_faith" else ""
    if reach == "border_other_faith":
        # P6: a secret_only faith (atheism) has no pulpits and can sanctify no
        # holy cause (any OTHER faith may still sanctify one against its realm).
        try:
            from db import religion_catalog as _rc
            if faith and _rc.get(faith).get("secret_only"):
                return []
        except Exception:
            pass
    busy = {m["target_tid"] for m in _missions(state)
            if m.get("state") in ACTIVE and m.get("owner_pid") == pid
            and m.get("kind") == kind}
    day = int(day_ord) if day_ord is not None else None
    out = []
    for tid in sorted(g["loc"]):
        if tid in own or tid in busy:
            continue
        if g["holder"].get(tid) == pid:
            continue
        loc = g["loc"][tid]
        if reach == "kin_or_border":
            if not (loc in near or (g["dj"].get(tid) and g["dj"][tid] in own_dj)):
                continue
        elif reach == "within_2":
            if loc not in near:
                continue
        elif reach == "border_other_faith":
            their = g["faith"].get(tid)
            if loc not in near or not their or not faith or their == faith:
                continue
        if day is not None and _has_live_claim(conn, pid, tid,
                                               spec["claim_kind"], day):
            continue
        out.append({"id": tid, "name": _title_name(g, tid)})
    return out


# ---------------------------------------------------------------------------
# The officer
# ---------------------------------------------------------------------------

def _role_tokens(conn, pid, kind):
    spec = MISSION_KINDS[kind]
    return _seat_tokens(conn, pid, spec["role"])


def _seat_tokens(conn, ruler=None, role=None):
    if role is None and ruler is None and isinstance(conn, str):
        conn, role = None, conn
    role = str(role or "").strip().lower()
    toks = {role}
    if role == "captain":
        toks.add("captain of the guard")
    elif role == "chaplain" and conn is not None and ruler:
        # The faith's chaplain title: the ruler's OWN public faith (council_engine._chaplain_faith
        # writes that one) AND the state religion of his titles (a chaplain seated before he
        # changed faith still carries it, and must be found, not duplicated).
        faiths = []
        row = _one(conn, "MATCH (c:Character {id: $p})-[:FOLLOWS_RELIGION]->"
                         "(r:ReligionNode) RETURN r.id ORDER BY r.id", {"p": ruler})
        if row and row[0]:
            faiths.append(row[0])
        for (rid,) in _rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->"
                                  "(t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
                                  "RETURN r.id ORDER BY r.id", {"p": ruler}):
            faiths.append(rid)
            break
        for faith in faiths:
            row = _one(conn, "MATCH (r:ReligionNode {id: $r}) "
                             "RETURN coalesce(r.chaplain_title, '')", {"r": faith})
            if row and row[0]:
                toks.add(str(row[0]).strip().lower())
    return toks


@pass_memo.memo("om.seat_holder",
                r"council_of|roles|is_dead|FOLLOWS_RELIGION|HOLDS_TITLE|STATE_RELIGION|chaplain_title",
                key=lambda ruler, role: (ruler, str(role or "").strip().lower()))
def seat_holder(conn, ruler, role):
    """The cid of the living soul who holds `role` on `ruler`'s council."""
    if not ruler:
        return ""
    toks = _seat_tokens(conn, ruler, role)
    for cid, roles in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
                  "AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.roles ORDER BY c.id", {"p": ruler}):
        if any(str(r).strip().lower() in toks for r in (roles or [])):
            return cid
    if str(role or "").strip().lower() == "captain":
        unstamped = _one(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.council_of, '') = '' "
            "AND coalesce(c.is_dead, false) = false "
            "AND 'Captain of the Guard' IN c.roles "
            "RETURN c.id ORDER BY c.id LIMIT 1",
        )
        if unstamped:
            from db import council_engine as _ce
            _ce.stamp_unstamped_captains(conn)   # the narrow path, never the world-wide pass
            for cid, roles in _rows(
                    conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
                          "AND coalesce(c.is_dead, false) = false "
                          "RETURN c.id, c.roles ORDER BY c.id", {"p": ruler}):
                if any(str(r).strip().lower() in toks for r in (roles or [])):
                    return cid
    return ""


def officer_of(conn, pid, kind):
    """The cid of the seated officer who works this kind of matter, or ''."""
    return seat_holder(conn, pid, MISSION_KINDS[kind]["role"])


def _officer_holds(conn, pid, kind, officer_cid):
    if MISSION_KINDS[kind]["role"] == "any":      # an inquiry: any seat of the council
        row = _one(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.council_of, '') = $p "
                         "AND coalesce(c.is_dead, false) = false RETURN c.id",
                   {"c": officer_cid, "p": pid})
        return bool(row)
    toks = _role_tokens(conn, pid, kind)
    row = _one(conn, "MATCH (c:Character {id: $c}) WHERE "
                     "coalesce(c.council_of, '') = $p AND "
                     "coalesce(c.is_dead, false) = false RETURN c.roles",
               {"c": officer_cid, "p": pid})
    return bool(row) and any(str(r).strip().lower() in toks
                             for r in (row[0] or []))


def active_of(state, cid):
    """The officer's active matter (running or recalling), or None."""
    for m in _missions(state):
        if m.get("officer_cid") == cid and m.get("state") in ACTIVE:
            return m
    return None


def _riding_home(m, day):
    return is_travel(m) and m.get("state") not in ACTIVE \
        and m.get("state") != "caught" and int(m.get("home_day") or 0) > int(day)


def on_duty(state, cid, day=None):
    """Home and free for his standing duty: no matter afoot, not riding home
    from one. (Held men are the caller's to check: dungeon.edge_of.)"""
    if not cid:
        return False
    day = int(day if day is not None else (state.get("day") or 0))
    if active_of(state, cid):
        return False
    return not any(m.get("officer_cid") == cid and _riding_home(m, day)
                   for m in _missions(state))


def at_home_watching(state, cid, day=None):
    """Free for his standing duty OR sweeping the lord's own court / looking
    into a held deed: such a spymaster never leaves the keep, so he is not
    'away' (council_engine.abroad_why, the book's duty line)."""
    if on_duty(state, cid, day):
        return True
    m = active_of(state, cid)
    if m is None or m.get("kind") not in HOME_KINDS:
        return False
    day = int(day if day is not None else (state.get("day") or 0))
    return not any(x.get("officer_cid") == cid and _riding_home(x, day)
                   for x in _missions(state))


def stand_down(state, cid, day=None):
    """Call off the home matter (a court sweep, a look into a deed) this
    officer is about: he never left the keep, so he is simply stood down. The
    caller saves the state. True when a matter was ended."""
    m = active_of(state, cid)
    if m is None or m.get("kind") not in HOME_KINDS:
        return False
    m["state"], m["result"] = "cancelled", "stood down"
    return True


def abroad_cids(conn, state=None, day=None):
    """Officers whose mission has them away: on the road or at a foreign
    court (active travelling matters), riding home, or held after one."""
    state = state if state is not None else _fe()._load_state(conn)
    day = int(day if day is not None else _today(conn))
    out = set()
    caught = []
    for m in _missions(state):
        if not is_travel(m):
            continue
        if m.get("state") in ACTIVE or _riding_home(m, day):
            out.add(m.get("officer_cid"))
        elif m.get("state") == "caught":
            caught.append(m.get("officer_cid"))
    if caught:
        held = {r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
                  "WHERE c.id IN $ids RETURN c.id", {"ids": caught})}
        out |= held
    out.discard(None)
    return out


# ---------------------------------------------------------------------------
# Odds: the contest
# ---------------------------------------------------------------------------

def mission_p(kind, traits, prior_failed):
    """The base of the odds (the kind, the learned traits, prior failures),
    in one place so the probe can pin it. The contest adds to it."""
    p = MISSION_KINDS[kind]["base_p"]
    if any(t in traits for t in LEARNED_TRAITS):
        p += TRAIT_BONUS
    p += PRIOR_FAIL_BONUS * int(prior_failed)
    return max(P_MIN, min(P_MAX, p))


def _prior_failed(state, m):
    return sum(1 for o in _missions(state)
               if o is not m and o.get("state") == "failed"
               and o.get("owner_pid") == m.get("owner_pid")
               and o.get("kind") == m.get("kind")
               and o.get("target_tid") == m.get("target_tid"))


def odds_word(p):
    for edge, word in ODDS_WORDS:
        if p < edge:
            return word
    return ODDS_WORDS[-1][1]


def _target_ruler(g, m):
    tid = m.get("target_tid") or ""
    return g["holder"].get(tid) or m.get("target_cid") or ""


def contest_terms(conn, actor, counterpart, skill, base, regard_terms,
                  own_terms=None, *, lord=None, target=None):
    """Generic contest arithmetic shared by council missions and span pursuits.

    Returns `(p, terms)` where `p` is clamped to `P_MIN..P_MAX` and `terms` is
    `{"base", "skill", <regard_terms>, "own_<own_terms>"}`.
    """
    if not skill:
        s_off, s_cp = 10, 10
    else:
        s_off = _skill(conn, actor, skill)
        if isinstance(counterpart, (int, float)):
            s_cp = int(counterpart)
        elif isinstance(counterpart, str) and counterpart:
            s_cp = _skill(conn, counterpart, skill)
        else:
            s_cp = 8    # an ordinary counterpart sits at the skill mean (Knights II K10)
    terms = {"base": round(float(base), 3),
             "skill": round((s_off - s_cp) / SKILL_DIV, 3)}
    reg_from = target if target is not None else (
        counterpart if (isinstance(counterpart, str) and counterpart) else (lord or "")
    )
    reg_to = lord if (lord and own_terms is not None) else (actor or "")
    for name, w in (regard_terms or {}).items():
        terms[name] = round(_rel(conn, reg_from, reg_to, name) / 100.0 * w, 3)
    for name, w in (own_terms or {}).items():
        terms["own_" + name] = round(_rel(conn, actor, lord or "", name) / 100.0 * w, 3)
    p = max(P_MIN, min(P_MAX, sum(terms.values())))
    return p, terms


def contest(conn, m, state=None, g=None):
    """The contest for one mission, from the graph as it stands:
    {"p", "disc", "word", "betray", "counterpart", "terms": {...}}. Pure
    reads. `m` needs kind, officer_cid, owner_pid, target_tid."""
    kind = m["kind"]
    spec = MISSION_KINDS[kind]
    row = CONTEST[kind]
    g = g or _graph(conn)
    state = state if state is not None else {"missions": []}
    officer, lord = m.get("officer_cid") or "", m.get("owner_pid") or ""
    if kind == "investigate_court" or kind in DOMESTIC_KINDS:
        s_off = _skill(conn, officer, row["skill"])
        base = INVESTIGATE_NEUTRAL_BASE if kind == "investigate_court" else spec["base_p"]
        p, terms = contest_terms(conn, officer, INVESTIGATE_NEUTRAL_SKILL,
                                 row["skill"], base, {}, OWN_TERMS, lord=lord, target=lord)
        return {"p": round(p, 4), "disc": 0.0, "word": odds_word(p),
                "betray": False, "counterpart": "", "ruler": lord,
                "skill": s_off, "counter_skill": INVESTIGATE_NEUTRAL_SKILL,
                "terms": terms}
    ruler = _target_ruler(g, m)
    cp = seat_holder(conn, ruler, row["vs"]) if ruler else ""
    s_off = _skill(conn, officer, row["skill"])
    s_cp = _skill(conn, cp or ruler, row["skill"]) if (cp or ruler) else 8
    base = mission_p(kind, _traits_of(conn, officer) if officer else set(),
                     _prior_failed(state, m))
    p, terms = contest_terms(conn, officer, cp or ruler, row["skill"], base,
                             row["terms"], OWN_TERMS, lord=lord, target=ruler)
    disc = 0.0
    if spec.get("discovery_p"):
        disc = spec["discovery_p"] - (s_off - s_cp) / DISC_SKILL_DIV
        for name, w in row["disc"].items():
            disc += _rel(conn, ruler, lord, name) / 100.0 * w
        disc = max(0.02, min(0.9, disc))
    if kind in CONVERSION_KINDS:
        # The faith terms: host fervour, the two doctrines' stance, a woman
        # preacher at a court that bars her (and the capture risk that comes of
        # each). Pure reads; the p is re-clamped over the full set of terms.
        from db import conversion_missions as cm
        extra, disc_add = cm.contest_extras(conn, m, g, ruler)
        terms.update(extra)
        p = max(P_MIN, min(P_MAX, sum(terms.values())))
        disc = max(0.02, min(0.9, disc + disc_add))
    betray = _rel(conn, officer, lord, "opinion") < BETRAY_OPINION
    return {"p": round(p, 4), "disc": round(disc, 4), "word": odds_word(p),
            "betray": betray, "counterpart": cp, "ruler": ruler,
            "skill": s_off, "counter_skill": s_cp, "terms": terms}


# ---------------------------------------------------------------------------
# Road and work
# ---------------------------------------------------------------------------

def _fort_of(conn, cid):
    try:
        from db.household_generator import _fort_around
        f = _fort_around(conn, cid)
        if f:
            return f
    except Exception:
        pass
    try:
        from db import dungeon
        return dungeon._home_of(conn, cid)
    except Exception:
        return ""


def _seat_fort(conn, ruler):
    try:
        from db import dungeon
        return dungeon._home_of(conn, ruler)
    except Exception:
        return ""


def work_days(kind, skill):
    lo, hi = MISSION_KINDS[kind]["work"]
    s = max(0, min(20, int(skill)))
    return int(round(hi - (hi - lo) * s / 20.0))


def _courier_days(conn, a, b):
    from db import diplomacy
    return diplomacy.courier_days(conn, a, b)


# ---------------------------------------------------------------------------
# Actions: start
# ---------------------------------------------------------------------------

def _new_id(state, day_ord):
    seq = int(state.get("mission_seq") or 0) + 1
    state["mission_seq"] = seq
    return f"mis_{int(day_ord)}_{seq}"


def start_mission(conn, pid, title_id, kind, officer_cid, target_tid, day_ord,
                  state=None, ai=False, g=None):
    """Set an officer on a matter. Gates: the kind exists; the seal is the
    lord's (the player); the officer sits on his council in the right role,
    is home and free (no other matter, not riding home, not held); the target
    is eligible; the treasury holds one month's cost (CHECKED, not paid — the
    sweep charges it monthly; the AI pays nothing). A travelling kind puts him
    on the road. With `state` given (the AI pass inside daily_step) the state
    is mutated, not saved. -> {"ok", "reason", "line"} (+ "id")."""
    def no(reason):
        return {"ok": False, "reason": reason, "line": reason}
    spec = MISSION_KINDS.get(kind)
    if not spec or kind in SOUL_KINDS or kind in ("inquire", "search"):   # each has its own door
        return no("there is no such matter to set a man to")
    treasury = 0
    if not ai:
        row = _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->"
                         "(t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                   {"p": pid, "t": title_id})
        if not row:
            return no("that seal is not yours")
        treasury = int(row[0] or 0)
    if not officer_cid or not _officer_holds(conn, pid, kind, officer_cid):
        return no(f"you have no {spec['role']} to set to it")
    fe = _fe()
    own_save = state is None
    if own_save:
        state = fe._load_state(conn)
    day = int(day_ord)
    P = _pron(conn, officer_cid)         # bf1107 H-UI-1: she/her of a woman in the seat
    if active_of(state, officer_cid):
        return no(f"{P['he']} is already about another matter")
    if not on_duty(state, officer_cid, day):
        return no(f"{P['he']} is still on the road home")
    try:
        from db import dungeon
        if dungeon.edge_of(conn, officer_cid):
            return no(f"{P['he']} is held at another's pleasure")
    except Exception:
        pass
    g = g or _graph(conn)
    if kind in CONVERSION_KINDS:
        from db import conversion_missions as cm
        if cm.pulpitless(conn, pid):
            return no("a faith without clergy sends no preacher")
    if not any(t["id"] == target_tid for t in
               eligible_targets(conn, pid, kind, title_id, day, g=g, state=state)):
        return no(f"that county is out of {P['his']} reach" if spec["reach"] != "realm"
                  else f"that court will not receive {P['him']}")
    if kind == "sanctify_cause":
        faith = _lord_faith(conn, g, _subtree(g, title_id) if title_id
                            else _held_titles(conn, pid), pid)
        if _fervor(conn, faith) < spec["needs_fervor"]:
            return no("the faithful are too cool for a cause")
    if not ai and treasury < spec["cost_month"]:
        return no("the treasury cannot bear a month of it")
    mid = _new_id(state, day)
    m = {"id": mid, "kind": kind, "officer_cid": officer_cid,
         "owner_pid": pid, "title_id": title_id or "", "target_tid": target_tid,
         "started_day": day, "due_day": day + int(spec.get("days") or 0),
         "cost_month": 0 if ai else spec["cost_month"], "state": "running",
         "result": "", "ai": bool(ai)}
    name = _title_name(g, target_tid)
    if spec.get("travel"):
        ruler = g["holder"].get(target_tid) or ""
        home = _fort_of(conn, officer_cid) or _seat_fort(conn, pid)
        domestic = kind in DOMESTIC_KINDS
        county_id = str(g["loc"].get(target_tid) or "")
        if domestic:
            from db import council_inspections as _ci
            dest = _ci.county_dest_for(conn, county_id, home) or ""
        elif kind == "convert_county":
            from db import titles as _titles       # the county's own fort, not its holder's seat
            dest = _titles.county_fort(conn, target_tid) or ""
        else:
            dest = _seat_fort(conn, ruler)
        if not home or not dest:
            return no("no road can be found to that court")
        player = _player_id(conn)
        # The player's own officer rides a real road; so does a foreign
        # embassy bound for the player's own hall, and a foreign preacher bound
        # for the player's own county or court (he is seen to come). The rest is
        # days alone.
        physical = (pid == player) or (
            (kind == "embassy" or kind in CONVERSION_KINDS) and ruler == player)
        road = None
        if physical:
            from db import noble_travel
            if domestic:
                road = noble_travel.start_errand(officer_cid, _name(conn, officer_cid), home, dest, mid, host_cid=ruler, conn=conn, allow_short=True, public=bool(spec.get("public", True)), reason="inspection", county_id=county_id)
            else:
                road = noble_travel.start_errand(officer_cid, _name(conn, officer_cid), home, dest, mid, host_cid=ruler)
        if road is None:
            road = 1 if domestic else _courier_days(conn, home, dest)
            physical_road = False
        else:
            physical_road = True
        work = work_days(kind, _skill(conn, officer_cid, CONTEST[kind]["skill"]))
        m.update({"travel": True, "target_cid": ruler, "home_fort": home,
                  "dest_fort": dest, "road_days": int(road),
                  "work_days": int(work), "arrive_day": day + int(road),
                  "due_day": day + int(road) + int(work),
                  "home_day": day + 2 * int(road) + int(work),
                  "physical": bool(physical), "road_built": physical_road,
                  "recall_inst": ""})
        if domestic:
            m["county_id"] = county_id
            m["public"] = bool(spec.get("public", True))
        if kind in CONVERSION_KINDS:
            from db import conversion_missions as cm
            m["faith"] = cm.lord_faith(conn, pid)       # the faith he carries
    _missions(state).append(m)
    if own_save:
        fe._save_state(conn, state)
    if kind == "convert_county":
        line = (f"The {spec['role']} rides to preach in {name}; the road is "
                f"{m['road_days']} day{'s' if m['road_days'] != 1 else ''}, "
                f"and the work there {m['work_days']} more.")
    elif spec.get("travel"):
        line = (f"The {spec['role']} rides for the court of {name}; the road is "
                f"{m['road_days']} day{'s' if m['road_days'] != 1 else ''}, "
                f"and the work there {m['work_days']} more.")
    else:
        line = f"The {spec['role']} sets about the matter of {name}."
    return {"ok": True, "reason": "", "id": mid, "due_day": m["due_day"],
            "line": line}


def start_look_into(conn, pid, deed_id, day_ord=None, state=None):
    """Set the lord's seated spymaster to look into ONE held deed whose belief
    is not yet 'certain' (duration: 3..6 days, keyed by deed_id). Refuses when
    the lord has no seated spymaster, does not hold the deed, holds it as
    'certain' already, or a look_into for it is already running.
    -> {"ok", "reason", "id", "mission_id", "due_day", "deed_id", "officer_cid", "line"}."""
    def no(reason):
        return {"ok": False, "reason": reason, "line": reason}
    did = str(deed_id or "").strip()
    if not did:
        return no("no deed named")
    if not pid:
        return no("no lord named")
    officer_cid = seat_holder(conn, pid, "spymaster")
    if not officer_cid or not _officer_holds(conn, pid, "look_into", officer_cid):
        return no("you have no seated spymaster")
    from db import deeds
    if deeds.has_word_cols(conn):
        row = _one(
            conn,
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "RETURN coalesce(r.via, ''), coalesce(r.belief, '')",
            {"c": pid, "d": did},
        )
    else:
        row = _one(
            conn,
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "RETURN coalesce(r.via, ''), ''",
            {"c": pid, "d": did},
        )
    if not row:
        return no("you do not hold that deed")
    bel = deeds.belief_of(row[0] or "", row[1] or "")
    if bel == "certain":
        return no("you are already certain of that deed")
    fe = _fe()
    own_save = state is None
    if own_save:
        state = fe._load_state(conn)
    day = int(day_ord if day_ord is not None else _today(conn))
    if any(m.get("state") in ACTIVE and m.get("owner_pid") == pid
           and m.get("kind") == "look_into" and m.get("deed_id") == did
           for m in _missions(state)):
        return no("your spymaster is already looking into that deed")
    P = _pron(conn, officer_cid)         # bf1107 H-UI-1
    if active_of(state, officer_cid):
        return no(f"{P['he']} is already about another matter")
    if not on_duty(state, officer_cid, day):
        return no(f"{P['he']} is still on the road home")
    try:
        from db import dungeon
        if dungeon.edge_of(conn, officer_cid):
            return no(f"{P['he']} is held at another's pleasure")
    except Exception:
        pass
    days = 3 + (zlib.crc32(f"look_into|days|{did}".encode()) % 4)
    mid = _new_id(state, day)
    due_day = day + int(days)
    m = {"id": mid, "kind": "look_into", "officer_cid": officer_cid,
         "owner_pid": pid, "title_id": "", "target_tid": "",
         "deed_id": did, "start_belief": bel, "started_day": day,
         "due_day": due_day, "cost_month": 0, "state": "running",
         "result": "", "ai": False}
    _missions(state).append(m)
    if own_save:
        fe._save_state(conn, state)
    line = "The spymaster sets about looking into the matter."
    return {"ok": True, "reason": "", "id": mid, "mission_id": mid,
            "due_day": due_day, "deed_id": did,
            "officer_cid": officer_cid, "line": line}


# ---------------------------------------------------------------------------
# Actions: recall by post
# ---------------------------------------------------------------------------

def _county_of(conn, loc):
    if not loc:
        return ""
    try:
        from db import rider_fog
        return rider_fog._county_of_place(conn, loc) or loc
    except Exception:
        return loc


def locate_officer(conn, cid):
    """Where an officer is, for a courier's fuse (diplomacy.where_is,
    kind 'officer'): on a mission's road, the county under him; at their
    court, their fort; otherwise where he stands."""
    state = _fe()._load_state(conn)
    m = active_of(state, cid)
    if m and is_travel(m):
        if m.get("physical"):
            try:
                from db import noble_travel
                v = noble_travel.errand_of(m["id"])["visit"]
                if v and v.get("dest"):
                    return v["dest"]          # a guest at their court
            except Exception:
                pass
            try:
                import tick_engine
                from db import rider_fog
                for r in tick_engine._positioned_journeys():
                    j = r.get("_j") or {}
                    if j.get("char_id") == cid and j.get("v") == 2:
                        c = rider_fog.county_at(conn, r["x"], r["y"])
                        if c:
                            return c
            except Exception:
                pass
        day = _today(conn)
        if day >= int(m.get("arrive_day") or 0):
            return m.get("dest_fort") or None
        if day <= int(m.get("started_day") or 0):
            return m.get("home_fort") or None
        frac = (day - int(m["started_day"])) / max(1, int(m.get("road_days") or 1))
        return m.get("dest_fort") if frac >= 0.5 else m.get("home_fort")
    try:
        from db import spy_staff
        # a placed spy agent (on the road or at a foreign court): spy_staff knows where; it
        # falls back to LOCATED_IN itself when he is no agent of ours
        return spy_staff.locate_agent(conn, cid, state=state)
    except Exception as exc:
        print(f"[missions] agent locator skipped: {exc}")
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                     "(l:LocationNode) RETURN l.id ORDER BY l.id", {"c": cid})
    return row[0] if row else None


def _turn_home(conn, m, day):
    """The recall has reached him: the matter ends, and a travelling officer
    turns for home. Mutates m; the road is noble_travel's."""
    if not is_travel(m):
        m["state"], m["result"] = "cancelled", "called off"
        return
    m["state"], m["result"] = "recalled", "called home"
    back = None
    if m.get("physical"):
        try:
            from db import noble_travel
            back = noble_travel.end_errand(m["id"], day, conn=conn)
        except Exception as exc:
            print(f"[missions] road home for {m['id']} not built: {exc}")
    if back is None or (not m.get("road_built") and back == 0):
        if day < int(m.get("arrive_day") or 0):
            back = max(0, day - int(m.get("started_day") or day))
        else:
            back = int(m.get("road_days") or 0)
    m["home_day"] = day + int(back)


def cancel_mission(conn, pid, mission_id, day_ord=None):
    """Recall the officer — by POST. Instant only while he is still in the
    lord's county (a claim worked at home, or a rider who has not yet left
    it); otherwise a `mission_recall` instrument rides to wherever he is,
    the matter stops rolling ('recalling') and the rider's arrival turns him
    for home. A second recall is refused. No refund."""
    fe = _fe()
    state = fe._load_state(conn)
    day = int(day_ord if day_ord is not None else _today(conn))
    for m in _missions(state):
        if m["id"] != mission_id or m.get("owner_pid") != pid:
            continue
        if m.get("state") == "recalling":
            return {"ok": False, "reason": "a rider is already on the road to the officer"}
        if m.get("state") != "running":
            return {"ok": False, "reason": "that matter is already settled"}
        from db import diplomacy as dp
        here = _county_of(conn, dp.where_is(conn, pid))
        there = _county_of(conn, locate_officer(conn, m["officer_cid"]))
        instant = bool(here) and here == there
        if instant:
            _turn_home(conn, m, day)
            fe._save_state(conn, state)
            if is_travel(m) and int(m.get("home_day") or 0) > day:
                line = "The officer is called back before leaving the county."
            else:
                line = "The matter is called off."
            return {"ok": True, "reason": "", "instant": True, "line": line,
                    "lines": [line]}
        inst = dp.send(conn, "mission_recall", pid, m["officer_cid"],
                       {"mission_id": m["id"], "kind": m["kind"],
                        "target_tid": m.get("target_tid") or ""},
                       day, to_kind="officer", to_ident=m["officer_cid"])
        m["state"] = "recalling"
        m["recall_inst"] = inst["id"]
        m["recall_day"] = int(inst["arrive_day"])
        fe._save_state(conn, state)
        dp.after_commit(conn, inst.get("letters") or [])
        n = max(0, int(inst["arrive_day"]) - day)
        _pr = _pron(conn, m["officer_cid"])     # bf1107 H-UI-1
        line = (f"A rider goes after {_pr['him']} with the letter of recall; it should "
                f"reach {_pr['him']} in {n} day{'s' if n != 1 else ''}.")
        return {"ok": True, "reason": "", "instant": False, "line": line,
                "lines": [line], "arrive_day": int(inst["arrive_day"])}
    return {"ok": False, "reason": "no such matter"}


def _recall_narrate(conn, inst):
    from db import diplomacy as dp
    p = inst.get("payload") or {}
    pid = dp.player_id(conn)
    who = dp.label_of(conn, pid, inst.get("to_cid"))
    label = MISSION_KINDS.get(p.get("kind"), {}).get("label", "his matter")
    by = "You" if inst.get("from_cid") == pid else dp.label_of(conn, pid,
                                                                inst.get("from_cid"))
    return f"{by} call{'' if by == 'You' else 's'} {who} home from the errand to {label}."


def register_kinds():
    from db import diplomacy as dp
    dp.register_kind("mission_recall", narrate=_recall_narrate)
    dp.register_locator("officer", locate_officer)
    try:
        from db import spy_staff
        spy_staff.register_kinds()      # spy_order / spy_stand_down (C6a)
    except Exception as exc:
        print(f"[missions] spy staff kinds not registered: {exc}")


def _recall_arrived(conn, m, day):
    iid = m.get("recall_inst") or ""
    if not iid:
        return True
    try:
        from db import diplomacy as dp
        inst = dp.load_state(conn)["instruments"].get(iid)
    except Exception:
        return day >= int(m.get("recall_day") or 0)
    if not inst:
        return day >= int(m.get("recall_day") or 0)
    if inst.get("state") in ("arrived", "answered", "void"):
        # finance's catch-up replays days AFTER diplomacy stepped to today:
        # the rider reached him on his own day, not before (replay-safe).
        return day >= int(inst.get("arrived_day") or inst.get("arrive_day") or 0)
    return False


# ---------------------------------------------------------------------------
# The daily step
# ---------------------------------------------------------------------------

_ROLE_WORD = {"fabricate_claim": "chancellor", "forge_pretext": "spymaster",
              "sanctify_cause": "chaplain", "embassy": "chancellor",
              "spy_on_realm": "spymaster", "look_into": "spymaster"}


def _tiding(kind, outcome, name, P=None):
    # bf1107 H-UI-1: P = the officer's pronouns (_pron); the masculine stays the default
    P = P or {"he": "he", "his": "his", "him": "him"}
    if kind == "fabricate_claim":
        return {"done": f"The chancellor's clerks have found the old deed of {name}.",
                "failed": f"The chancellor's clerks found nothing in the rolls of {name}."
                }.get(outcome)
    if kind == "forge_pretext":
        return {"done": f"The spymaster's forger has finished his work on {name}.",
                "failed": f"The spymaster's man brought back nothing of use on {name}.",
                "discovered": f"The spymaster's forgery touching {name} has been found out."
                }.get(outcome)
    if kind == "sanctify_cause":
        return {"done": f"The chaplain has found warrant in the law of the faith against {name}.",
                "failed": f"The chaplain found no warrant against {name}, "
                          "and the high clergy are displeased."}.get(outcome)
    if kind == "embassy":
        return {"done": f"The chancellor's embassy to {name} is well received; "
                        f"{P['he']} turns for home.",
                "failed": f"The chancellor's embassy to {name} came to nothing; "
                          f"{P['he']} turns for home.",
                "shut": f"The gates of {name} were shut to the chancellor's embassy.",
                "moot": f"The embassy to {name} is moot; the chancellor turns for home.",
                }.get(outcome)
    if kind in CONVERSION_KINDS:
        where = "in" if kind == "convert_county" else "at the court of"
        return {"done": f"The chaplain's preaching {where} {name} has borne fruit; "
                        f"{P['he']} turns for home.",
                "partial": f"The chaplain's preaching {where} {name} won only a few; "
                           f"{P['he']} turns for home.",
                "failed": f"The chaplain's preaching {where} {name} fell on deaf ears; "
                          f"{P['he']} turns for home.",
                "shut": f"The gates of {name} were shut to the chaplain.",
                "caught": f"The chaplain has not come back from {name}: word is {P['he']} "
                          "was taken as a heretic preacher, and is held there.",
                "moot": f"The chaplain's errand to {name} is moot; {P['he']} turns for home.",
                }.get(outcome)
    if kind == "search":      # the report itself is WORD; a bare search and an ended one are tidings
        return {"nothing": "Your officer searched the chamber and found nothing of note.",
                "cancelled": "A search you set going is ended: the one who ran it can no longer "
                             "carry it on."}.get(outcome)
    if kind == "inquire":     # the report itself is WORD; only an ended inquiry is a tiding
        return {"cancelled": "An inquiry you set going is ended: the one who ran it can no longer "
                             "carry it on."}.get(outcome)
    if kind in SOUL_KINDS:
        return {"cancelled": "A watch you set going is ended: the one who kept it can no longer "
                             "carry it on.",
                "nothing": "Your spymaster kept the watch and saw nothing of note."}.get(outcome)
    if kind == "investigate_court":
        # Fixed narration; it says nothing of what the sweep found or missed.
        return {"swept": f"Your spymaster ends {P['his']} sweep of the court."}.get(outcome)
    if kind in DOMESTIC_KINDS:
        if kind == "covert_outing":
            return {"done": f"Your spymaster returns quietly from {P['his']} business."}.get(outcome)
        return {"done": f"Your {MISSION_KINDS[kind]['role']} has finished inspecting {name}; {P['he']} turns for home."}.get(outcome)
    if kind == "spy_on_realm":
        return {"done": f"The spymaster's report on {name} is in hand; {P['he']} turns for home.",
                "failed": f"The spymaster learned nothing of worth at the court of "
                          f"{name}; {P['he']} turns for home.",
                "caught": f"The spymaster has not come back from {name}: word is {P['he']} "
                          "was taken, and is held there.",
                "moot": f"The spying on {name} is moot; the spymaster turns for home.",
                }.get(outcome)
    return None


def _mint_claim(conn, pid, tid, claim_kind, day):
    if not _has_live_claim(conn, pid, tid, claim_kind, day):
        conn.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:CLAIM_ON {kind: $k, since_day: $d, "
            "expires_day: $e}]->(t)",
            {"c": pid, "t": tid, "k": claim_kind,
             "d": int(day), "e": int(day) + CLAIM_YEARS_DAYS})


def _resolve_claim(conn, state, m, g, day):
    """The three claim kinds, as they always resolved — now with the contest
    in the odds. Returns the outcome word."""
    spec = MISSION_KINDS[m["kind"]]
    pid, tid = m["owner_pid"], m["target_tid"]
    due = m["due_day"]
    c = contest(conn, m, state, g)
    if spec.get("discovery_p") and \
            h01(f"mission|{m['id']}|{due}|disc") < c["disc"]:
        m["state"], m["result"] = "discovered", "forgery found out"
        ruler = g["holder"].get(tid)
        if ruler:
            _fe()._bump_opinion(conn, ruler, pid, DISCOVERY_OPINION)
            if m.get("ai") and ruler == _player_id(conn):
                _guard("forged pretext notice", _notify_forged_pretext_caught,
                       conn, state, m, g, pid, ruler, tid)
        return "discovered"
    if c["betray"] and h01(f"betray|{m['id']}|{due}") < BETRAY_P:
        m["state"], m["result"] = "failed", "nothing found"
        return "failed"
    if h01(f"mission|{m['id']}|{due}") < c["p"]:
        m["state"], m["result"] = "done", spec["claim_kind"]
        _mint_claim(conn, pid, tid, spec["claim_kind"], day)
        return "done"
    m["state"], m["result"] = "failed", "nothing found"
    return "failed"


def _notify_forged_pretext_caught(conn, state, m, g, plotter_cid, pid_player, tid):
    """Spec §6.4 (OI-3038 notice): AI caught forging a pretext on player land."""
    from db import dungeon as _dg, instrument_cover, post_engine as pe
    sender = seat_holder(conn, pid_player, "spymaster") or seat_holder(conn, pid_player, "chancellor") or plotter_cid
    body = f"Agents of {_name(conn, plotter_cid) or 'a rival lord'} were caught forging a pretext upon {_title_name(g, tid)}; the false claim has been voided."
    _push_tiding(state, body)
    if not sender or sender == pid_player: return
    lid = pe.create_letter(conn, sender, pid_player, body, intent="news", signed=True, origin="instrument")
    if not lid: return
    row = _one(conn, "MATCH (i:ItemNode {id: $id}) RETURN i.blob", {"id": lid})
    blob = json.loads(row[0]) if row and row[0] else {}
    captive = bool(_dg.edge_of(conn, pid_player))
    blob.update({"urgent": True, "narration": True, "instrument": "forged_pretext_caught", "seal": "council"})
    seat = None if captive else pe.place_of_char(conn, pid_player)
    nook = pe.post_nook(conn, seat) if seat else None
    if nook: blob.update({"from_place": seat, "to_place": seat})
    conn.execute("MATCH (i:ItemNode {id: $id}) SET i.blob = $b", {"id": lid, "b": json.dumps(blob)})
    if captive: pe._give_to_player(conn, pe.load_letter(conn, lid), pid_player, state="delivered_hand")
    elif nook: pe._place_item(conn, lid, nook)
    else: pe._give_to_player(conn, pe.load_letter(conn, lid), pid_player, state="delivered_hand")
    instrument_cover.queue(conn, lid, {"id": f"fpretext:{m['id']}", "kind": "forged_pretext_caught", "from_cid": sender, "to_cid": pid_player}, body)


def _figures(conn, top):
    """The spy's report: the SAME snapshot the live REAL sheet is built from
    (realm_knowledge.snapshot_figures), read as of today from `top`'s own
    stores - levy pool, companies, knights, renders, unrest, works, shares."""
    from db import realm_knowledge as rk
    return rk.snapshot_figures(conn, top)


def _now_min(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not row or row[0] is None:
        return 0
    return row[0].toordinal() * 1440 + int(row[1] or 480)


def _learn(conn, viewer, subject, names, via):
    if not viewer or not subject or viewer == subject:
        return
    from db import skills
    minute = _now_min(conn)
    for n in names:
        try:
            skills.learn_skill(conn, viewer, subject, n, via, minute)
        except Exception as exc:
            print(f"[missions] learn {n} skipped: {exc}")


def _guard(label, fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as exc:
        print(f"[missions] {label} skipped: {exc}")
        return None


def _capture(conn, m, captor_top, day):
    """A man of the mission is taken at the court he was sent to. His road
    and his stay go first (his own bed back), then the dungeon's door; an AI
    captor's ransom demand rides at once. The cause is the kind's: a spy is
    taken as a 'spy', a preacher as a 'heretic'."""
    from db import dungeon
    officer = m["officer_cid"]
    if m.get("physical"):
        from db import noble_travel
        _guard("drop errand", noble_travel.drop_errand, m["id"])
    reason = HERETIC_REASON if m.get("kind") in CONVERSION_KINDS else CAUGHT_REASON
    ok = dungeon.capture(conn, officer, captor_top, day, reason)
    if not ok:
        return False
    rec = dungeon.load_state(conn)["p"].get(officer) or {}
    captor = rec.get("captor") or ""
    if captor and captor != _player_id(conn) and not dungeon.ransom_in_flight(conn, rec):
        _guard("ransom demand", dungeon.apply_fate, conn, captor, officer,
               "ransom", by="ai", day=day)
    return True


def _resolve_travel(conn, state, m, g, day, pid_player):
    """embassy / spy_on_realm at their court, due today. Terminal state first,
    then each side effect guarded. Returns the outcome word."""
    kind = m["kind"]
    lord, tid, officer = m["owner_pid"], m["target_tid"], m["officer_cid"]
    ruler = g["holder"].get(tid) or ""
    top = tid
    if not ruler or ruler == lord:
        m["state"], m["result"] = "moot", "the realm changed hands"
        return "moot"
    lord_top = _top_title_of(g, lord)
    due = m["due_day"]
    c = contest(conn, m, state, g)
    m["odds"] = c["p"]
    if kind in CONVERSION_KINDS:
        from db import conversion_missions as cm
        return cm.resolve(conn, state, m, g, day, pid_player, c, ruler)
    if kind == "embassy":
        if lord_top and _at_war(conn, g, lord_top, tid):
            m["state"], m["result"] = "failed", "the gates were shut"
            return "shut"
        if h01(f"mission|{m['id']}|{due}") < c["p"]:
            gain = EMBASSY_OPINION[0] + int(h01(f"embassy|{m['id']}|gain") *
                                            (EMBASSY_OPINION[1] - EMBASSY_OPINION[0] + 1))
            m["state"], m["result"] = "done", f"opinion +{gain}"
            if ruler != pid_player:          # the lord's mind is his own
                _guard("embassy opinion", _fe()._bump_opinion, conn, ruler, lord,
                       gain)
            from db import realm_knowledge as rk
            _guard("embassy known", rk.record_known, conn, lord, top,
                   day + EMBASSY_KNOWN_DAYS)
            if lord == pid_player:
                # The official picture of their trade, in words (v2.8). Only the player's
                # embassy keeps one: nothing in the AI's choices reads it.
                _guard("embassy trade picture", lambda: rk.record_trade(
                    conn, lord, top, day, day + EMBASSY_KNOWN_DAYS,
                    rk.trade_picture(conn, top)))
            if lord == pid_player:
                # The person: his diplomacy seen across the table; his other
                # skills as far as the chancellor's own eye can judge them.
                names = ["diplomacy"]
                if c["skill"] >= 8:
                    names.append("stewardship")
                if c["skill"] >= 12:
                    names.append("learning")
                if c["skill"] >= 16:
                    names += ["martial", "intrigue"]
                _guard("embassy skills", _learn, conn, lord, ruler, names, "embassy")
            from db import diplomacy as dp
            _guard("proposal bonus", dp.note_embassy, conn, lord, top, day,
                   day + EMBASSY_KNOWN_DAYS)
            if lord == pid_player:
                def _embassy_word():
                    from db import word
                    realm = _title_name(g, top)
                    origin_id = (word.seat_of(conn, lord) or m.get("home_fort")
                                 or _fort_of(conn, officer) or "")
                    word.send_word(
                        conn,
                        facts=[f"Your envoy is back from {realm}, with word of how things stand there."],
                        subjects=[s for s in (ruler, officer) if s and s != lord] or [officer],
                        origin_id=origin_id,
                        scope=word.HOUSEHOLD,
                        kind="embassy",
                        bearer=officer,
                        at_minute=int(day) * 1440 + 600,
                    )
                _guard("embassy word", _embassy_word)
            return "done"
        m["state"], m["result"] = "failed", "came to nothing"
        return "failed"
    # spy_on_realm
    betrayed = c["betray"] and h01(f"betray|{m['id']}|{due}") < BETRAY_P
    if betrayed or h01(f"mission|{m['id']}|{due}|disc") < c["disc"]:
        m["state"], m["result"] = "caught", "taken as a spy"
        _guard("caught", _caught_side_effects, conn, m, ruler, top, day)
        return "caught"
    if h01(f"mission|{m['id']}|{due}") < c["p"]:
        m["state"], m["result"] = "done", "a report"
        from db import realm_knowledge as rk
        # The report is of the ruler's own (highest) title: the tier a ruler
        # reads at (realm_knowledge.figures_tier).
        _guard("spy report", lambda: rk.record_report(
            conn, lord, top, day, _figures(conn, top)))
        def _spy_intent():
            seen_i = rk.inspect_court_ambition(conn, top, "sure")
            if seen_i:
                rk.record_intent(
                    conn, lord, top, "sure", reached_day=day, seen_day=day,
                    target_top=seen_i["target_top"], stage=seen_i["stage"],
                    cause=seen_i["cause"], signs=seen_i["signs"],
                    source="spymaster", carrier_cid=officer)
            else:
                rk.clear_intent(conn, lord, top, seen_day=day)
        _guard("spy intent", _spy_intent)
        if lord == pid_player:
            _guard("spy skills", _learn, conn, lord, ruler,
                   ["intrigue", "martial"], "spy_report")
            # "Secrets and dirt ... the difference between a chancellor going and a
            # spymaster going" (user, 10-24): one fresh secret of the court (v2.8).
            sec = _guard("spy secret", _spy_secret, conn, m, lord, ruler, top, day)
            if sec:
                m["secret"] = sec
            def _spy_word():
                from db import word
                realm = _title_name(g, top)
                origin_id = (word.seat_of(conn, lord) or m.get("home_fort")
                             or _fort_of(conn, officer) or "")
                sec_did = (sec or {}).get("summary_key") or None
                sec_about = (sec or {}).get("about_cid") or ""
                word.send_word(
                    conn,
                    facts=[f"Your spymaster is back from {realm}, with what he learned there."],
                    subjects=[s for s in (sec_about, ruler, officer) if s and s != lord] or [officer],
                    origin_id=origin_id,
                    scope=word.HOUSEHOLD,
                    kind="spy_on_realm",
                    bearer=officer,
                    at_minute=int(day) * 1440 + 600,
                    deed_id=sec_did,
                )
            _guard("spy word", _spy_word)
        return "done"
    m["state"], m["result"] = "failed", "nothing of worth"
    return "failed"


def _court_of(conn, ruler):
    """The ruler and the living souls on his council: the court a spy can hear of."""
    return [ruler] + [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
              "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"p": ruler})]


def _spy_secret(conn, m, lord, ruler, top, day):
    """ONE secret of the ruler or his court that the lord does not already know, or None.

    A secret IS a Deed a soul is in that would shame it and that few know
    (deeds.entries_of - the same read the dossier's "What they hide" makes), so the
    lord learns it the way he learns any deed: deeds.learn, via "evidence" (a spy brings
    proof, not hearsay), no heart moved (feel=False) and no witness turn queued. The
    soul's NAME comes with it through name_knowledge's one door (a spy at their court
    heard it said) - never HAS_MET: he has not met them.

    Fresh = the lord holds no KNOWS_DEED edge to it, or only a stranger's glimpse
    ('saw_unknown'). The pick is the lowest keyed die over the fresh ones, so a second
    mission to the same court brings a DIFFERENT secret and, when none is left, nothing.
    -> {"about_cid", "kind", "summary_key" (the Deed id)} - ids, not prose."""
    from db import deeds, secret_store, name_knowledge, familiarity
    fresh = []
    for cid in _court_of(conn, ruler):
        # The dossier also shows the soul's OLDEST secret when the lord holds the bare
        # KNOWS_FACT{secret} flag and no deed of theirs (player_api): that one is known.
        flagged = ""
        if "secret" in familiarity.learned_facts(conn, lord, cid):
            flagged = deeds.secret_deed_for(conn, cid)
        for e in secret_store.read(conn, cid):
            did = e.get("deed_id")
            if not did or did == flagged:
                continue
            via = deeds.via_of(conn, lord, did)
            if via and via not in ("saw_unknown", "told_unknown", "pieced_unknown"):
                continue
            fresh.append((h01(f"spysecret|{m['id']}|{did}"), cid, e.get("kind") or "",
                          did, via))
    if not fresh:
        return None
    fresh.sort()
    _h, about, kind, did, via = fresh[0]
    minute = int(day) * 1440 + 600
    if via in ("saw_unknown", "told_unknown", "pieced_unknown"):
        deeds.set_via(conn, lord, did, "evidence")
    else:
        deeds.learn(conn, lord, did, "evidence", minute, feel=False, queue=False)
    name_knowledge.ensure_knows_name(conn, lord, about, "spy_report", minute)
    from db import realm_knowledge as rk
    rk.record_secret(conn, lord, top, day, about, kind, did)
    return {"about_cid": about, "kind": kind, "summary_key": did}


def _caught_side_effects(conn, m, ruler, top, day):
    lord = m["owner_pid"]
    _capture(conn, m, top, day)
    if ruler == _player_id(conn):
        return          # at the lord's own court: the tiding is his news
    _fe()._bump_opinion(conn, ruler, lord, CAUGHT_OPINION)
    try:
        from db import word
        fort = m.get("dest_fort") or ""
        what = ("a heretic preacher" if m.get("kind") in CONVERSION_KINDS
                else "a spy")
        word.send_word(conn, facts=[f"{word.tok(m['officer_cid'])} was taken as "
                                    f"{what} at the court of {word.tok(ruler)}."],
                       subjects=[ruler, m["officer_cid"], lord],
                       origin_id=fort, scope="far",
                       kind=("heretic_caught" if m.get("kind") in CONVERSION_KINDS
                             else "spy_caught"))
    except Exception as exc:
        print(f"[missions] the rumour of a caught spy skipped: {exc}")


def _send_home(conn, m, day):
    """The work is done (however it ended): he turns for home."""
    if not is_travel(m) or m.get("state") == "caught":
        return
    back = None
    if m.get("physical"):
        try:
            from db import noble_travel
            back = noble_travel.end_errand(m["id"], day, conn=conn)
        except Exception as exc:
            print(f"[missions] road home for {m['id']} not built: {exc}")
    if back is None or (not m.get("road_built") and back == 0):
        back = int(m.get("road_days") or 0)
    m["home_day"] = day + int(back)


def _at_court(conn, m, day):
    """Is he at their court yet? A real road must have landed; a road-less
    mission is there by the day."""
    if day < int(m.get("arrive_day") or 0):
        return False
    if not _alive(conn, m.get("officer_cid") or ""):
        return True          # settled at the due day as 'gone'; no stay opens
    if not m.get("physical") or not m.get("road_built"):
        if m.get("physical"):
            from db import noble_travel
            if not noble_travel.errand_of(m["id"])["visit"]:
                _guard("open stay", noble_travel.open_errand_stay,
                       m["officer_cid"], _name(conn, m["officer_cid"]),
                       m.get("home_fort"), m.get("dest_fort"), m["id"], day,
                       host_cid=m.get("target_cid") or "")
        return True
    from db import noble_travel
    e = noble_travel.errand_of(m["id"], conn=conn)
    if e["visit"]:
        return True
    if m.get("kind") in DOMESTIC_KINDS and day >= int(m.get("due_day") or 0):
        return True
    j = e["journey"]
    if j is not None and str(j.get("kind")) == "npc_visit":
        return False             # still on the road out
    # Neither road nor stay (lost to a road event, a reload): he is there.
    _guard("open stay", noble_travel.open_errand_stay, m["officer_cid"],
           _name(conn, m["officer_cid"]), m.get("home_fort"),
           m.get("dest_fort"), m["id"], day, host_cid=m.get("target_cid") or "")
    return True


def _resolve_look_into(conn, state, m, day):
    """Settle a `look_into` mission on its due day (user's rule, WP-TRUTH).
    Gathers ONLY observable evidence (living knowers who hold the deed,
    witnesses/sources the officer could question) weighted by the officer's
    intrigue via a keyed hash h01('look_into|...') — NEVER reading d.rumour,
    rumour_origin, or rumour_by, and NEVER minting slander or calling
    mark_exposed from truth. Reports the officer's view ('believed' or 'heard',
    never 'certain') with his witness reasons; a low-skill officer can misread
    either way."""
    from db import deeds, word
    import justice_api
    lord = m["owner_pid"]
    officer = m["officer_cid"]
    did = str(m.get("deed_id") or "").strip()
    d = deeds.get(conn, did) if did else None
    if not d:
        m["state"], m["result"] = "moot", "no such deed"
        return "moot"
    if justice_api._conn is None:
        justice_api.configure(conn)
    minute = int(day) * 1440 + 600
    line = (justice_api.deed_sentence(conn, d, lord, minute) or "").strip().rstrip(".")
    cast = deeds.cast_of(conn, d)
    cast_cids = [c for c, _r in cast if c and c != lord]
    doers = {c for c, r in cast if r in deeds.DOER_ROLES}
    origin_id = (word.seat_of(conn, lord) or _fort_of(conn, officer)
                 or d.get("fort_id") or d.get("place_id") or "")

    # Observable evidence only: living non-doer knowers who hold the deed.
    wc = deeds.has_word_cols(conn)
    krows = _rows(
        conn,
        "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "WHERE coalesce(c.is_dead, false) = false "
        + ("RETURN c.id, coalesce(r.via, ''), coalesce(r.belief, ''), coalesce(r.hush_how, '') ORDER BY c.id"
           if wc else "RETURN c.id, coalesce(r.via, ''), '', '' ORDER BY c.id"),
        {"d": did},
    )
    # FIX-A: 'worldgen' is firsthand and 'certain' a belief like 'believed' (they were
    # doubters); a *_unknown knower holds the deed but not its doer, so he is weighed
    # yet never named (naming him would vouch for a doer he cannot name).
    _eye_vias = ("saw", "evidence", "confessed", "did", "worldgen")
    _unk_vias = deeds.UNKNOWN_DOER_VIAS
    firsthand, believers, doubters, unknowing, broken_seals = [], [], [], set(), []
    officer_eye = officer_bel = False
    _off_tr = _traits_of(conn, officer)
    for cid, via, raw_bel, hush_how in krows:
        if not cid or cid == lord or cid in doers:
            continue
        if hush_how == "seal":
            if cid != officer and not (_off_tr & {"honest", "zealous"}):
                from db import confession as _cf_li
                if _cf_li.try_break_seal(conn, officer, cid, did, day, reason="bribe").get("ok"):
                    broken_seals.append(cid)
            continue
        bel = deeds.belief_of(via or "", raw_bel or "") if wc else "believed"
        if cid == officer:      # his own knowledge weighs, but he is no witness he found
            officer_eye = via in _eye_vias and bel != "disbelieved"
            officer_bel = not officer_eye and bel in ("believed", "certain")
            continue
        if via in _unk_vias and bel != "disbelieved":
            unknowing.add(cid)
        if via in _eye_vias and bel != "disbelieved":
            firsthand.append(cid)
        elif bel in ("believed", "certain"):
            believers.append(cid)
        else:
            doubters.append(cid)

    intr = max(0, min(20, _skill(conn, officer, "intrigue")))
    find_p = max(0.30, min(0.95, 0.45 + intr * 0.025))
    found_eye = list(dict.fromkeys(broken_seals + [c for c in firsthand
                 if h01(f"look_into|find|{did}|{officer}|{c}") < find_p]))
    found_bel = [c for c in believers
                 if h01(f"look_into|find|{did}|{officer}|{c}") < find_p]

    # A poor officer can misjudge either way; a skilled one follows the witnesses.
    err_p = max(0.05, min(0.40, 0.35 - intr * 0.015))
    roll = h01(f"look_into|view|{did}|{officer}|{len(found_eye)}|{len(found_bel)}|{len(doubters)}")
    strong_ev = (bool(found_eye) or officer_eye
                 or len(found_bel) + (1 if officer_bel else 0) >= 2)
    holds = (roll >= err_p) if strong_ev else (roll < err_p)
    officer_view = "believed" if holds else "heard"

    _named_eye = [c for c in found_eye if c not in unknowing]
    _named_bel = [c for c in found_bel if c not in unknowing]
    named_wits = (_named_eye[:2] if _named_eye else _named_bel[:2])
    who_s = " and ".join(word.tok(c) for c in named_wits)
    # FR11 N6: a lord who holds the deed without its doer hears it told without the doer too,
    # unless a witness (or the officer's own eyes) names one: deed_sentence names INVOLVED_IN's actor.
    _lv = deeds.via_of(conn, lord, did)
    if _lv in _unk_vias and not named_wits and not officer_eye:
        line = (deeds.render_known(conn, lord, d, _lv, minute, when=False) or "").strip().rstrip(".")
    if holds:
        if _named_eye:
            fact = (f"You bade me look into it: {line}. {who_s} gave firsthand "
                    f"word of it; in my judgement it holds.")
        elif _named_bel:
            fact = (f"You bade me look into it: {line}. {who_s} {'hold' if len(named_wits) > 1 else 'holds'} it to be "
                    f"so; in my judgement it holds.")
        else:
            fact = (f"You bade me look into it: {line}. I found no eyewitness, "
                    f"yet from what talk I heard I think it holds.")
    else:
        if named_wits:
            fact = (f"You bade me look into it: {line}. Though {who_s} spoke "
                    f"of it, the tale did not hold together in my judgement.")
        else:
            fact = (f"You bade me look into it: {line}. I found no witness who "
                    f"could vouch for it; I doubt it holds.")

    m["state"], m["result"] = "done", officer_view
    m["witnesses_found"] = list(named_wits)
    # A lord who holds the deed without its doer learns the doer only from a witness
    # who names one (or the officer's own eyes): otherwise the report carries his view
    # alone (belief, no deed - deeds.learn('told') would upgrade *_unknown and name him).
    report_did = did
    if (deeds.via_of(conn, lord, did) in _unk_vias and not named_wits
            and not officer_eye):
        report_did = ""
        cast_cids = [c for c in cast_cids if c not in doers]
    subjects = list(dict.fromkeys(named_wits + cast_cids))
    start_bel = str(m.get("start_belief") or "")
    word.send_word(
        conn,
        facts=[fact],
        subjects=subjects or [officer],
        origin_id=origin_id,
        scope=word.HOUSEHOLD,
        kind="look_into",
        bearer=officer,
        at_minute=minute,
        deed_id=report_did,
        belief={did: officer_view},
        belief_from=({did: start_bel} if start_bel else None),
    )
    return m["result"]


# ---------------------------------------------------------------------------
# THE INQUIRY (cases C5a-1, plan 10d): an officer of ANY seat works a case's deed at home - the
# trail the crime left and the souls who know it - and carries what he found back as WORD.
# What he says is what he said: nothing records whether it was true (a doer, a beneficiary, kin
# or a friend of the doer bends it; only the facts he kept, and a second officer, expose that).
# ---------------------------------------------------------------------------

INQUIRE_QUESTION_CAP = 4        # witnesses questioned in one inquiry
INQUIRE_FACTS_CAP = 7           # facts one report carries home
INQUIRE_SKILLED = 14            # a skill this far above the average of 10 shortens it a day
_SPEC_STEWARD = ("steward_skim", "reeve_skim")


def _iroll(m, *parts):
    """The inquiry's keyed die (mission id + parts): N daily passes or one catch-up agree."""
    return h01("inquire|" + str(m["id"]) + "|" + "|".join(str(p) for p in parts))


def _inquire_days(conn, officer, case_id):
    days = 3 + (zlib.crc32(f"inquire|days|{case_id}|{officer}".encode()) % 4)
    if max(_skill(conn, officer, "intrigue"), _skill(conn, officer, "stewardship")) >= INQUIRE_SKILLED:
        days -= 1
    return days


def _warm_worked(conn, case_id):
    """CASES C8: a man set to work a case warms it at once (a cold inquiry says so only until
    someone works it). Fail-soft."""
    if not case_id:
        return
    try:
        from db import justice_engine as je
        je.warm_case(conn, str(case_id))
    except Exception as exc:
        print(f"[missions] case not warmed: {exc}")


def start_inquiry(conn, pid, case_id, officer_cid, day_ord=None, state=None):
    """Set `officer_cid` (a living seated councillor of `pid`, ANY seat) to work an OPEN INQUIRY
    case (state 'inquiry' only: a charged case is the court's). Refuses a dead / held / busy
    officer or the same officer already on the same case; a different officer may take it too.
    Opens the inquiry (justice_engine.open_inquiry) naming him. Mirrors start_look_into's state
    load/save. -> {"ok", "mission_id", "reason", "id", "due_day", "case_id", "officer_cid", "line"}."""
    def no(reason):
        return {"ok": False, "mission_id": "", "reason": reason, "line": reason}
    cid_s, off = str(case_id or "").strip(), str(officer_cid or "").strip()
    if not cid_s or not off or not pid:
        return no("no case or officer named")
    from db import justice_engine as je
    case = je.case_of(conn, cid_s)
    if not case:
        return no("no such case")
    if case["state"] != "inquiry":
        return no("only an open inquiry can be looked into; this matter is already before a court or done")
    if not case.get("deed_id"):
        return no("there is nothing in the record to look into")
    # HIS OWN GROUND (§10a.7): a matter in another lord's land is that lord's court's - the player
    # may petition, bribe or spy, not send his officers to inquire. The same test the card uses.
    if (case.get("detail_obj") or {}).get("inquiry", {}).get("by") != pid:
        try:
            import justice_api
            _places, _counties = justice_api._player_counties(pid, conn)
            if not ({case.get("fort_id"), case.get("county_id")} & (set(_places) | set(_counties))):
                return no("that matter lies outside your lands")
        except Exception as exc:
            print(f"[missions] inquire ground check skipped: {exc}")
    if not _officer_holds(conn, pid, "inquire", off):
        return no("that is not one of your living councillors")
    P = _pron(conn, off)
    try:
        from db import dungeon
        if dungeon.edge_of(conn, off):
            return no(f"{P['he']} is held at another's pleasure")
    except Exception:
        pass
    fe = _fe()
    own_save = state is None
    if own_save:
        state = fe._load_state(conn)
    day = int(day_ord if day_ord is not None else _today(conn))
    if any(x.get("state") in ACTIVE and x.get("kind") == "inquire" and x.get("case_id") == cid_s
           and x.get("officer_cid") == off for x in _missions(state)):
        return no(f"{P['he']} is already looking into that matter")
    if active_of(state, off):
        return no(f"{P['he']} is already about another matter")
    if not on_duty(state, off, day):
        return no(f"{P['he']} is still on the road home")
    try:
        res = je.open_inquiry(conn, case["deed_id"], investigator_cid=off, opened_by=pid)
    except Exception as exc:
        print(f"[missions] open_inquiry skipped: {exc}")
        res = {"ok": True}
    if not res.get("ok"):
        return no(res.get("reason") or "the inquiry could not be opened")
    mid = _new_id(state, day)
    due_day = day + int(_inquire_days(conn, off, cid_s))
    _missions(state).append(
        {"id": mid, "kind": "inquire", "officer_cid": off, "owner_pid": pid, "title_id": "",
         "target_tid": "", "deed_id": case["deed_id"], "case_id": cid_s, "started_day": day,
         "due_day": due_day, "cost_month": 0, "state": "running", "result": "", "ai": False})
    _warm_worked(conn, cid_s)
    _IHINT["at"] = -999          # C7b: the pump looks again for a question to walk
    _guard("first question", _inq_question_day, conn, _missions(state)[-1], day, state)   # he sets out the same day
    if own_save:
        fe._save_state(conn, state)
    return {"ok": True, "mission_id": mid, "reason": "", "id": mid, "due_day": due_day,
            "case_id": cid_s, "officer_cid": off, "line": "Your officer sets about the matter."}


def _inquire_gone(conn, m):
    """R3 liveness, every day, point queries: (outcome, why), or None when it can run on. The case
    leaving 'inquiry' (charged, settled, folded) is 'moot' - the lord's own act, no tiding; the
    officer dead / dismissed / off the council / arrested is 'cancelled' (a tiding)."""
    k = _one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.state", {"k": m.get("case_id") or ""})
    if not k:
        return ("moot", "the case is gone")
    if k[0] != "inquiry":
        return ("moot", "the matter is no longer an inquiry")
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), "
                     "coalesce(c.council_of, '')", {"c": m["officer_cid"]})
    if not row:
        return ("cancelled", "the officer is gone")
    if row[0]:
        return ("cancelled", "the officer is dead")
    if row[1] != m["owner_pid"]:
        return ("cancelled", "the officer is no longer your councillor")
    from db import dungeon
    if dungeon.edge_of(conn, m["officer_cid"]):
        return ("cancelled", "the officer is held")
    return None


SEARCH_SEATS = ("marshal", "spymaster")


def start_search(conn, pid, officer_cid, target_cid, case_id="", day_ord=None, state=None):
    """Send `officer_cid` (the lord's marshal or spymaster) to search `target_cid`'s sleeping room,
    due the next day (cases C6b). `case_id` optional: with one, what he finds is written to the case.
    -> {"ok", "mission_id", "reason", "due_day", "line"}."""
    def no(reason):
        return {"ok": False, "mission_id": "", "reason": reason, "line": reason}
    off, tgt, cid_s = str(officer_cid or "").strip(), str(target_cid or "").strip(), str(case_id or "").strip()
    if not pid or not off or not tgt:
        return no("no officer or soul named")
    if off == tgt:
        return no("he cannot search his own chamber")
    from db import strongbox
    if cid_s:
        from db import justice_engine as je
        if not je.case_of(conn, cid_s):
            return no("no such case")
    if not any(seat_holder(conn, pid, s) == off for s in SEARCH_SEATS):
        return no("only your marshal or your spymaster can be sent to search")
    room = strongbox.sleeping_room(conn, tgt)
    if not room or not _one(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false "
                                  "RETURN c.id", {"c": tgt}):
        return no("there is no chamber of his to search")
    from db import search as _search
    if tgt == pid or not _search.keep_authority(conn, pid, room, [tgt]):
        return no("that chamber is not in your keep to search")
    P = _pron(conn, off)
    try:
        from db import dungeon
        if dungeon.edge_of(conn, off):
            return no(f"{P['he']} is held at another's pleasure")
    except Exception:
        pass
    fe = _fe()
    own_save = state is None
    if own_save:
        state = fe._load_state(conn)
    day = int(day_ord if day_ord is not None else _today(conn))
    if active_of(state, off):
        return no(f"{P['he']} is already about another matter")
    if not on_duty(state, off, day):
        return no(f"{P['he']} is still on the road home")
    mid = _new_id(state, day)
    _missions(state).append(
        {"id": mid, "kind": "search", "officer_cid": off, "owner_pid": pid, "title_id": "",
         "target_tid": "", "target_cid": tgt, "room_id": room, "deed_id": "", "case_id": cid_s,
         "started_day": day, "due_day": day + 1, "cost_month": 0, "state": "running", "result": "",
         "ai": False})
    _warm_worked(conn, cid_s)
    if own_save:
        fe._save_state(conn, state)
    return {"ok": True, "mission_id": mid, "reason": "", "due_day": day + 1,
            "line": "Your officer goes to search the chamber."}


def _search_gone(conn, m):
    """Liveness (cancelled, a tiding): the officer dead / off the council / held."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), "
                     "coalesce(c.council_of, '')", {"c": m["officer_cid"]})
    if not row:
        return ("cancelled", "the officer is gone")
    if row[0]:
        return ("cancelled", "the officer is dead")
    if row[1] != m["owner_pid"]:
        return ("cancelled", "the officer is no longer your councillor")
    from db import dungeon
    if dungeon.edge_of(conn, m["officer_cid"]):
        return ("cancelled", "the officer is held")
    return None


def _resolve_search(conn, state, m, day):
    """Settle a `search` on its due day: the same search the lord makes (db/search.officer_search),
    findings written to the case by the officer, carried home by WORD exactly as an inquiry's report
    is (bearer = the officer; the facts are the DYN_FIND_* fills). Nothing found: a plain tiding."""
    import dialogue_dynamic_ext as ddx
    from db import search as _search, finance_model as fm, word
    lord, officer = m["owner_pid"], m["officer_cid"]
    case_id = m.get("case_id") or ""
    if case_id and not _search.held_case(conn, lord, case_id):
        case_id = ""            # a case the lord does not hold takes no findings and ties nothing
    found, res = _search.officer_search(conn, officer, m.get("room_id") or "", case_id, lord)
    m["state"], m["result"] = "done", "found" if found else "nothing"    # terminal FIRST
    from db import summons      # cases C6c: the lord's officer searched for him: no cause, his wrong
    _tied_find = (any(e["tied"] or e.get("book_type") == "hidden_tally" for e in res["items"])
                  or any(f.get("k") == "witchcraft" for f in found))
    _guard("unlawful search", summons.on_search, conn, lord, res["owners"], case_id,
           _tied_find, m.get("room_id") or "", int(day) * 1440 + 600)
    if not found:
        return "nothing"
    if case_id:
        from db import justice_engine as je
        _guard("findings", je.add_findings, conn, case_id, [dict(f, d=day) for f in found])
    t = word.tok
    listed = {e["id"]: e for e in res["items"]}
    facts, named = [], {officer}
    for f in found:
        o = f["c"][0] if f["c"] else ""
        named.add(o)
        if f["k"] == "item":
            facts.append(ddx.fill(ddx.DYN_FIND_ITEM, item=listed.get(f["r"], {}).get("name") or "a thing",
                                  owner=t(o)))
        elif f["k"] == "box":
            pence = int(f["r"] or 0)
            facts.append(ddx.fill(ddx.DYN_FIND_BOX, owner=t(o),
                                  coin=fm.fmt_lsd(pence) if pence > 0 else "nothing"))
        elif f["k"] == "letter":
            gist = (listed.get(f["r"], {}).get("gist") or "its words were unclear").rstrip(".")
            facts.append(ddx.fill(ddx.DYN_FIND_LETTER, owner=t(o), gist=gist))
        elif f["k"] == "witchcraft":
            item_lbl = f.get("t") or listed.get(f["r"], {}).get("name") or "witching goods"
            facts.append(ddx.fill(ddx.DYN_FIND_WITCHCRAFT, item=item_lbl, who=t(o)))
    origin = word.seat_of(conn, lord) or _fort_of(conn, officer) or ""
    m["word_id"] = _guard("report", word.send_word, conn, facts=facts,
                          subjects=[officer] + sorted(named - {officer, ""}),
                          origin_id=origin, scope=word.HOUSEHOLD, kind="inquire", bearer=officer,
                          at_minute=int(day) * 1440 + 600, deed_id=None, case_ids=[])
    return "found"


def _inq_resist(conn, w, how, by, fond):
    """How hard a witness holds his tongue (R5): hushed by `how` - threatened: his fear of the
    husher less half his boldness; asked: his regard of him; paid: his greed - else (fond of the
    doer) his boldness plus deceit. Floored so no one is a certain talker."""
    from db import temperament
    vals = temperament.values_of(conn, w)
    bold, greed = int(vals.get("boldness", 0)), int(vals.get("greed", 0))
    tr = _traits_of(conn, w)
    deceit = (20 if "deceitful" in tr else 0) + (15 if "schemer" in tr else 0) \
        - (20 if "honest" in tr else 0)
    if by and how == "threatened":
        r = rel(conn, w, by, "fear") - bold // 2
    elif by and how == "asked":
        r = rel(conn, w, by, "opinion")
    elif by and how == "paid":
        r = max(0, greed) + 20
    else:
        r = bold + deceit
    return max(20, r)


def _inq_witnesses(conn, did):
    """The living souls who SAW the deed (or saw a stranger at it): [(cid, via, hushed_by, how)]."""
    from db import deeds
    extra = ", coalesce(r.hushed_by, ''), coalesce(r.hush_how, '')" if deeds.has_word_cols(conn) \
        else ", '', ''"
    return [tuple(r) for r in _rows(
        conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) WHERE r.via IN "
              "['saw', 'saw_unknown'] AND coalesce(c.is_dead, false) = false "
              f"RETURN c.id, r.via{extra} ORDER BY c.id", {"d": did})]


def _inq_descriptor(conn, cid):
    from db import name_knowledge as nk
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, c.gender, c.dob, "
                     "coalesce(c.is_noble, false)", {"c": cid})
    if not row:
        return "a stranger"
    try:
        age = None
        if row[2]:
            age = max(0, int(_today(conn) - row[2].toordinal()) // 365)
        return nk.stranger_descriptor(row[0] or [], row[1], age, bool(row[3])).lower()
    except Exception:
        return "a stranger"


def _inq_prior(state, m, case):
    """FR7 THE TRAIL WARMS: {witness: earlier inquiries on this case that questioned her about a
    stranger she saw}. Read only from what is stored: the settled missions kept in state (their
    board heard a saw_unknown from her) and the case file's witness_unknown findings (deduped per
    officer, so one per officer). Both can undercount; the larger stands."""
    by_m, by_f = {}, {}
    for o in _missions(state or {}):
        if o is m or o.get("kind") != "inquire" or o.get("state") in ACTIVE \
                or not (o.get("case_id") == m.get("case_id")
                        or (m.get("deed_id") and o.get("deed_id") == m.get("deed_id"))):
            continue
        for w in {h.get("c") for h in (o.get("board") or {}).get("heard") or ()
                  if h.get("k") == "saw_unknown" and h.get("c")}:
            by_m[w] = by_m.get(w, 0) + 1
    for f in ((case or {}).get("detail_obj") or {}).get("found") or ():
        if isinstance(f, dict) and f.get("k") == "witness_unknown" and f.get("r"):
            by_f[f["r"]] = by_f.get(f["r"], 0) + 1
    return {w: max(by_m.get(w, 0), by_f.get(w, 0)) for w in set(by_m) | set(by_f)}


_VIOLENT_LAUNDRY_KINDS = frozenset({
    "murder", "slaying", "bite", "vampire_bite", "assault", "violence", "brawl", "duel", "ambush", "execution"})


def _inq_laundry_owners(conn, did, tr, officer, day):
    """Circumstantial non-oracle owners of bloodstained laundry (basket or mem_laundry_*) within +-3d."""
    from db import deeds, dressing, outfit_store, wardrobe
    d = deeds.get(conn, did) if did else None
    if str((d or {}).get("kind") or (tr or {}).get("kind") or "").lower() not in _VIOLENT_LAUNDRY_KINDS:
        return [], ""
    deed_day = max(1, int(d["minute"]) // 1440) if d and d.get("minute") else int(day or 1)
    fort_id = str((d or {}).get("fort_id") or _fort_of(conn, officer) or "")
    same_fort = lambda rid: (not fort_id) or (not rid) or ((dressing._fort_of_room(conn, rid) or fort_id) == fort_id)  # noqa: E731
    owners, ref = set(), ""
    if outfit_store.has_column(conn, "ItemNode", "blob"):
        for iid, raw, ow in _rows(
                conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') STARTS WITH $p "
                      "AND coalesce(i.blob, '') CONTAINS '\"in_station\"' AND coalesce(i.blob, '') CONTAINS '\"blood\"' "
                      "OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) RETURN i.id, i.blob, o.id ORDER BY i.id",
                {"p": outfit_store.GARMENT_PREFIX}):
            b = wardrobe._parse_blob(raw) or {}
            in_st, st = b.get("in_station"), b.get("stain")
            if isinstance(in_st, dict) and isinstance(st, dict) and st.get("kind") == "blood" and ow:
                if abs(max(1, int(st.get("at_min") or 0) // 1440) - deed_day) <= 3 and same_fort(in_st.get("room")):
                    owners.add(ow); ref = ref or iid
    for _w, mid, dt, summ, ow, rid in _rows(
            conn, "MATCH (w:Character)-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT_CHARACTER]->(o:Character) "
                  "WHERE m.id STARTS WITH 'mem_laundry_' AND coalesce(w.is_dead, false) = false "
                  "OPTIONAL MATCH (m)-[:OCCURRED_AT]->(l:LocationNode) "
                  "RETURN w.id, m.id, m.current_date, m.subjective_summary, o.id, l.id ORDER BY m.id, o.id"):
        if "blood" in str(summ or "").lower() and dt and ow and abs(dt.toordinal() - deed_day) <= 3 and same_fort(rid):
            owners.add(ow); ref = ref or mid
    return sorted(owners)[:3], ref


def _inq_witchcraft_clues(conn, did, tr, officer, day, case=None):
    """Zero-oracle physical witching evidence (room, chest, or carried — planted or genuine alike)."""
    if conn is None:
        return [], "", ""
    from db import deeds, dressing, outfit_store, search as _srch
    if not outfit_store.has_column(conn, "ItemNode", "blob"):
        return [], "", ""
    d = deeds.get(conn, did) if did else None
    dk = str((d or {}).get("kind") or (tr or {}).get("kind") or "").lower()
    ck = str((case or {}).get("crime") or (d or {}).get("crime_key") or "").lower()
    det = (case or {}).get("detail_obj") or {}
    if not (ck in ("heresy", "poison") or dk.startswith("witch_")
            or det.get("witchcraft") or det.get("maleficia")
            or (dk == "concealment" and (str((d or {}).get("ref_id") or "").lower() == "witch"
                                         or "witch" in ((d or {}).get("facts") or ())))):
        return [], "", ""
    fort_id = str((d or {}).get("fort_id") or (case or {}).get("fort_id") or _fort_of(conn, officer) or "")
    same_fort = lambda rid: (not fort_id) or (not rid) or ((dressing._fort_of_room(conn, rid) or fort_id) == fort_id)  # noqa: E731
    accused = str((case or {}).get("accused_id") or "")
    lethal_set = frozenset({"slow_poison", "hex_poppet"})
    hits = []
    for iid, iname, bonus, raw, ow, at_rid in _rows(
            conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') CONTAINS 'witch_item' "
                  "OR coalesce(i.blob, '') CONTAINS 'hex_poppet' OR coalesce(i.blob, '') CONTAINS 'slow_poison' "
                  "OR coalesce(i.blob, '') CONTAINS 'ward_charm' OR coalesce(i.blob, '') CONTAINS 'fen_nightshade' "
                  "OR coalesce(i.blob, '') CONTAINS 'grave_moss' OR lower(coalesce(i.name, '')) CONTAINS 'poppet' "
                  "OR lower(coalesce(i.name, '')) CONTAINS 'nightshade' OR lower(coalesce(i.name, '')) CONTAINS 'grave moss' "
                  "OR lower(coalesce(i.name, '')) CONTAINS 'ward charm' OR lower(coalesce(i.name, '')) CONTAINS 'slow poison' "
                  "OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) OPTIONAL MATCH (i)-[:ITEM_AT]->(r:LocationNode) "
                  "RETURN i.id, i.name, coalesce(i.bonus, ''), i.blob, o.id, r.id ORDER BY i.id"):
        b = _srch._blob(raw)
        wk = _srch.witch_evidence_kind(iname, b, bonus)
        if not wk:
            continue
        pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
        rid = str((pl or {}).get("room") or at_rid or (b.get("kept") if b.get("kept") not in (None, "", "carried") else "") or "")
        keeper = ""
        if rid:
            if not same_fort(rid):
                continue
            ro = _srch.owners_of(conn, rid)
            keeper = ow if ow in ro else (ro[0] if ro else "")
        elif ow:
            if fort_id and (_fort_of(conn, ow) or fort_id) != fort_id:
                continue
            keeper = ow
        if keeper and keeper != officer and _alive(conn, keeper):
            hits.append((0 if (wk in lethal_set and keeper == accused) else (1 if wk in lethal_set else (2 if keeper == accused else 3)),
                         iid, keeper, iname or wk.replace("_", " "), wk))
    if not hits:
        return [], "", ""
    hits.sort(key=lambda t: (t[0], t[1], t[2]))
    lethal_hits = [h for h in hits if h[4] in lethal_set]
    pick = lethal_hits if lethal_hits else hits
    holders = list(dict.fromkeys(h[2] for h in pick))[:3]
    return holders, pick[0][1], pick[0][3]


_COIN_CLUE_KINDS = frozenset({"theft", "embezzlement", "housebreak", "cutpurse", "pickpocket", "robbery", "smuggling", "forestalling"})


def _inq_extra_clues(conn, m, did, d, tr, officer, lord, victims, case, intr, stew):
    """Zero-oracle diversified clues: physical trace/stolen item, hidden tally, strongbox/spend anomaly,
    and alibi/schedule contradictions. Never reads `doers` or `d.rumour`."""
    from db import dressing, outfit_store, search as _srch, strongbox
    out = []
    dk, ck = str((d or {}).get("kind") or (tr or {}).get("kind") or "").lower(), str((case or {}).get("crime") or (d or {}).get("crime_key") or "").lower()
    fort_id = str((d or {}).get("fort_id") or (tr or {}).get("place") or (case or {}).get("fort_id") or "")
    skip = {officer, lord, ""} | set(victims or ())
    same_fort = lambda rid: (not fort_id) or (not rid) or ((dressing._fort_of_room(conn, rid) or fort_id) == fort_id)  # noqa: E731
    has_blob = outfit_store.has_column(conn, "ItemNode", "blob")
    # 1. Physical trace / stolen item (trail items or stolen_deed == did; physical keeper only)
    cands = sorted({str(x) for x in ((tr or {}).get("items") or ()) if x} | (
        {r[0] for r in _rows(conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') CONTAINS $d RETURN i.id ORDER BY i.id", {"d": did}) if r[0]}
        if (did and has_blob) else set()))
    for iid in cands:
        row = _one(conn, "MATCH (i:ItemNode {id: $i}) OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) "
                         "OPTIONAL MATCH (i)-[:ITEM_AT]->(r:LocationNode) RETURN i.name, i.blob, o.id, r.id ORDER BY i.id", {"i": iid})
        if not row: continue
        iname, b, ow, at_r = row[0] or "a thing", _srch._blob(row[1]), row[2] or "", row[3] or ""
        if b.get("seized") or (did and iid not in ((tr or {}).get("items") or ()) and str(b.get("stolen_deed") or "") != did): continue
        keeper = ow or ((_srch.owners_of(conn, at_r) or [""])[0] if at_r else "")
        if keeper in skip or (keeper and not _alive(conn, keeper)): continue
        if _iroll(m, "item", iid) < (0.55 if (at_r and not ow) else max(0.15, min(0.65, 0.22 + (intr - 10) * 0.035))):
            out.append({"k": "item", "c": [keeper] if keeper else [], "r": iid, "direct": False, "t": iname}); break
    # 2. Hidden tally (money crimes, zero-oracle ItemNode scan in same fort)
    if (dk in ("embezzlement", "theft") or ck in ("embezzlement", "theft")) and has_blob:
        for iid, iname, raw, at_r in _rows(conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') CONTAINS '\"hidden_tally\"' "
                                                 "OPTIONAL MATCH (i)-[:ITEM_AT]->(r:LocationNode) RETURN i.id, i.name, i.blob, r.id ORDER BY i.id"):
            b = _srch._blob(raw)
            rid = str(at_r or b.get("room_id") or "")
            if b.get("book_type") != "hidden_tally" or not same_fort(rid): continue
            keeper = str(b.get("steward_cid") or ((_srch.owners_of(conn, rid) or [""])[0] if rid else ""))
            if keeper in skip or not _alive(conn, keeper): continue
            if (not b.get("hidden_by")) or _iroll(m, "tally", iid) < max(0.20, min(0.85, 0.30 + (max(stew, intr) - 10) * 0.04)):
                out.append({"k": "hidden_tally", "c": [keeper], "r": iid, "direct": False, "t": iname or "a private tally"}); break
    # 3. Strongbox & spending-spike anomaly (coin crimes at a known fort; zero-oracle)
    is_coin = dk in _COIN_CLUE_KINDS or ck in _COIN_CLUE_KINDS or any(str(f).startswith("pence:") for f in ((d or {}).get("facts") or ()))
    if is_coin and fort_id and _iroll(m, "box_anom") < max(0.25, min(0.85, 0.35 + (max(stew, intr) - 10) * 0.04)):
        boxes = strongbox.box_owners(conn)
        cids = sorted(c for c in boxes if c not in skip)
        try: spend_map = (_fe()._load_state(conn).get("soul_spend_last") or {}) if cids else {}
        except Exception: spend_map = {}
        best = None
        for cid, roles, noble, council, hid in (_rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                "RETURN c.id, c.roles, coalesce(c.is_noble, false), coalesce(c.council_of, ''), coalesce(c.home_id, '') ORDER BY c.id", {"ids": cids}) if cids else ()):
            if not same_fort(strongbox.sleeping_room(conn, cid) or hid): continue
            base = strongbox.carry_allowance(roles, bool(noble), council)
            thr, coin = (max(180, 3 * base) if (noble or council) else max(48, base)), int(boxes.get(cid) or 0)
            sp = int(spend_map.get(cid) or 0) if isinstance(spend_map, dict) else 0
            excess = coin - thr + (base if sp >= max(30, base) else 0)
            if coin >= thr and (best is None or (excess, -coin) > (best[0], -best[1])): best = (excess, coin, cid)
        if best: out.append({"k": "box", "c": [best[2]], "r": str(best[1]), "direct": False})
    # 4. Alibi / schedule contradiction (heard elsewhere vs placement, else off-post at theft minute)
    heard = _board(m).get("heard") or ()
    placed = ({c for h in heard if h.get("k") in ("saw", "with") for c in (h.get("r") or ())}
              | {h["c"] for h in heard if h.get("k") == "at"} | set((tr or {}).get("present") or ()))
    bad_alibi = sorted({h["c"] for h in heard if h.get("k") == "elsewhere" and h.get("c") in placed and h.get("c") not in skip})
    r_id = (tr or {}).get("room") or ""
    r_nm = (_one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": r_id}) or [""])[0] if r_id else ""
    if bad_alibi:
        out.append({"k": "present", "c": bad_alibi[:4], "r": "alibi", "direct": False, "t": r_nm or ""})
    elif r_id and fort_id and (tr or {}).get("minute") and len((tr or {}).get("present") or ()) >= 2:
        try:
            from db import opening_crimes as _oc
            pres = [c for c in (tr.get("present") or ()) if c not in skip]
            where = _oc._where(conn, fort_id, [x for x in _oc._household(conn, fort_id) if x.get("cid") in set(pres)], int(tr["minute"]), ())
            near1 = _oc._near(conn, r_id, 1)
            off_post = sorted(c for c in pres if c in where and where[c] not in near1)
            if any(where.get(c) in near1 for c in pres) and 1 <= len(off_post) <= 3 and _iroll(m, "alibi") < max(0.25, min(0.85, 0.35 + (intr - 10) * 0.04)):
                out.append({"k": "present", "c": off_post, "r": "alibi", "direct": False, "t": r_nm or ""})
        except Exception as exc:
            print(f"[inquire] alibi check skipped: {exc}")
    # 5. Poison mystery leads (cupbearers & apothecaries from detail.poison_clues; zero-oracle)
    pc = ((case or {}).get("detail_obj") or {}).get("poison_clues")
    if isinstance(pc, dict):
        cup = [c for c in (pc.get("cupbearers") or ()) if c not in skip and _alive(conn, c)][:4]
        apo = [c for c in (pc.get("apothecaries") or ()) if c not in skip and _alive(conn, c)][:4]
        if cup: out.append({"k": "poison_lead", "c": cup, "r": "cupbearer", "direct": False})
        if apo: out.append({"k": "poison_lead", "c": apo, "r": "apothecary", "direct": False})
    return out


def _inq_clues(conn, m, day, did, tr, doers, officer, lord, prior=None, case=None):
    """What the officer's work turns up, honestly: [{k, c, r, direct, t?, led?}]. `direct` = it
    points at a doer (R6). Every die is keyed on the mission. `prior` (_inq_prior): a witness
    earlier inquiries already questioned is sought first, and each such inquiry warms his unmask
    chance - he comes with the earlier findings in hand (FR7: persistence pays)."""
    prior = prior or {}
    intr = _skill(conn, officer, "intrigue")

    def p_unmask(w):
        return min(0.9, intr / 30.0 + 0.25 * prior.get(w, 0))
    stew = _skill(conn, officer, "stewardship")
    clues = []
    present = [c for c in (tr.get("present") or ()) if c != officer]
    if present and _iroll(m, "roster") < max(0.15, min(0.95, 0.45 + (intr - 10) * 0.04)):
        ps = sorted(present, key=lambda c: _iroll(m, "pres", c))[:4]
        clues.append({"k": "present", "c": ps, "r": "", "direct": False})
    rec = tr.get("record") or {}
    if rec and _iroll(m, "record") < max(0.15, min(0.95, 0.5 + (stew - 10) * 0.04)):
        by = ""
        if rec.get("mode") == "booked_as" and rec.get("ledger_ids"):
            led = _one(conn, "MATCH (l:LedgerNode {id: $i}) RETURN l.lines", {"i": rec["ledger_ids"][0]})
            try:
                line = (json.loads(led[0] or "[]") or [{}])[0] if led else {}
            except (TypeError, ValueError, IndexError):
                line = {}
            by = str((line or {}).get("by") or "") if isinstance(line, dict) else ""
        if rec.get("mode") == "booked_as" and rec.get("ledger_ids"):
            ok = bool(by and isinstance(line, dict) and line.get("label"))   # only a clue the report can say
        else:
            ok = rec.get("entered") is not None and rec.get("real") is not None
        direct = bool(by in doers) if rec.get("mode") == "booked_as" else \
            bool(tr.get("spec") in _SPEC_STEWARD and doers)
        if ok:
            clues.append({"k": "record", "c": ([by] if by in doers else list(doers)[:1]) if direct else [],
                          "r": rec.get("mode") or "", "direct": direct,
                          "led": list(rec.get("ledger_ids") or ())})
    means = tr.get("means") or {}
    # PUBLIC custody only (finance_audit writes office_holders): a secret copy is never named; the
    # plain `holders` is read only on a legacy trail that lacks office_holders.
    keyed = means["office_holders"] if "office_holders" in means else means.get("holders")
    if means.get("kind") == "chest" and keyed:
        clues.append({"k": "keys", "c": list(keyed)[:4], "r": "", "direct": False})
    ws = sorted(_inq_witnesses(conn, did),          # FR7: a witness on the record is sought first
                key=lambda w: (0 if prior.get(w[0]) else 1, _iroll(m, "ask", w[0])))
    answered = {h.get("c") for h in _board(m)["heard"]}      # C7b: what he HEARD stands, never a re-roll
    # FR5 (crime-flow scenario run 9): a witness he QUESTIONED who saw someone she could not name
    # (a heard saw_unknown) was skipped below with the rest of `answered`, so his own wits never got
    # their one chance to unmask the doer - questioning the only witness made the inquiry blind. The
    # heard claim stands as it was (no second witness clue); only the unmask roll is his.
    if doers:
        for h in _board(m)["heard"]:
            w = h.get("c")
            if h.get("k") == "saw_unknown" and w and w not in (officer, lord) and w not in doers \
                    and _iroll(m, "unmask", w) < p_unmask(w):
                clues.append({"k": "unmask", "c": sorted(doers)[:1], "r": w, "direct": True})
                break
    ws = [w for w in ws if w[0] not in (officer, lord) and w[0] not in answered][:INQUIRE_QUESTION_CAP]
    for w, via, hby, how in ws:
        if w in doers:
            continue        # a doer denies it
        held = bool(hby) and not str(how).startswith("lapsed")
        fond = any(rel(conn, w, dr, "opinion") >= 40 for dr in doers)
        if held or fond:
            resist = _inq_resist(conn, w, how if held else "", hby if held else "", fond)
            if intr * 4 + _iroll(m, "beat", w) * 40 <= resist:
                clues.append({"k": "silent", "c": [], "r": w, "direct": False})
                continue
        if via == "saw" and doers:
            clues.append({"k": "witness", "c": sorted(doers)[:1], "r": w, "direct": True})
        elif via == "saw":
            continue
        else:
            # He saw someone he could not name: the sentence describes the DOER, never the witness,
            # and the witness is no suspect (c is empty). If the officer's intrigue unmasks the doer
            # it is a SEPARATE direct clue that renders no "X saw Y" (the witness could not say it).
            clues.append({"k": "witness_unknown", "c": [], "r": w, "direct": False,
                          "t": _inq_descriptor(conn, sorted(doers)[0]) if doers else "a stranger"})
            if doers and _iroll(m, "unmask", w) < p_unmask(w):
                clues.append({"k": "unmask", "c": sorted(doers)[:1], "r": w, "direct": True})
    lowners, lref = _inq_laundry_owners(conn, did, tr, officer, day)
    if lowners:
        clues.append({"k": "laundry", "c": lowners, "r": lref, "direct": False})
    wowners, wref, witem = _inq_witchcraft_clues(conn, did, tr, officer, day, case=case)
    if wowners:
        clues.append({"k": "witchcraft", "c": wowners, "r": wref, "direct": False, "t": witem})
    from db import deeds as _dd_iq
    _d_iq = _dd_iq.get(conn, did) if did else None
    _vics_iq = {((case or {}).get("victim_id") or ""), ((_d_iq or {}).get("victim_id") or "")} - {""}
    clues.extend(_guard("extra clues", _inq_extra_clues, conn, m, did, _d_iq, tr, officer, lord,
                        _vics_iq, case, intr, stew) or ())
    return clues


def _drop_bent_clues(clues, doers):
    dset = set(doers or ())
    out = []
    for c in clues:
        if c["direct"]:
            continue
        is_circ = (c["k"] in ("laundry", "witchcraft", "hidden_tally", "item", "box", "quarrel", "poison_lead")
                   or (c["k"] == "present" and c.get("r") == "alibi"))
        rem = [x for x in c["c"] if x not in dset] if is_circ else c["c"]
        if not is_circ or rem:
            out.append({**c, "c": rem} if is_circ else c)
    return out


def _inq_bend(conn, m, did, clues, doers, officer, lord, case=None):
    """R6: an officer who is a doer or bribed on this inquiry drops every direct clue
    against his party; a beneficiary, kin or friend (>= 40) of a doer rolls once (tie
    against his loyalty to the lord) to leave them all out. -> (kept clues, bent?)."""
    from db import supports
    bo = ((case or {}).get("detail_obj") or {}).get("bribed_officer")
    if isinstance(bo, dict) and bo.get("by") == officer and bo.get("for"):
        return _drop_bent_clues(clues, [bo["for"]]), True
    if officer in doers:
        return _drop_bent_clues(clues, doers), True
    tie = 0
    for dr in doers:
        t = 0
        op = rel(conn, officer, dr, "opinion")
        if op >= supports.OWES_SCORE:
            t += op
        if supports._is_kin(conn, officer, dr):
            t += 40
        mod, crooked = supports.audit_support(conn, officer, dr, [did])
        t += mod + (60 if crooked else 0)
        tie = max(tie, t)
    if tie <= 0:
        return clues, False
    tr = _traits_of(conn, officer)
    loyal = rel(conn, officer, lord, "opinion") + rel(conn, officer, lord, "trust") // 2 \
        + (15 if tr & {"loyal", "honest", "just"} else 0) \
        - (15 if tr & {"fickle", "deceitful", "greedy"} else 0)
    p = max(0.1, min(0.95, (tie - loyal + 50) / 100.0))
    # ONE roll per inquiry: he bends it (every direct clue dropped) or he does not - never a report
    # that keeps one pointing clue and drops another.
    if _iroll(m, "bend") < p:
        return _drop_bent_clues(clues, doers), True
    return clues, False


def _inq_suspect(conn, m, clues, doers, officer, lord, victims, bent, extra=None):
    """The soul his report names, or ''. Honest: the one the clues most point at (a direct clue
    counts twice; a tie names no one). Bent: the likeliest OTHER soul the kept clues point at.
    Never the lord, a victim, the officer himself or the dead (R6)."""
    score = dict(extra or {})       # C7b: what he HEARD the souls say (_inq_heard_scores)
    for c in clues:
        for s in c["c"]:
            score[s] = score.get(s, 0) + (2 if c["direct"] else 1)
    for x in {lord, officer} | set(victims) | (set(doers) if bent else set()):
        score.pop(x, None)
    if score:
        dead = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $i AND "
                                          "coalesce(c.is_dead, false) = true RETURN c.id",
                                    {"i": sorted(score)})}
        for x in dead:
            score.pop(x, None)
    if not score:
        return ""
    top = max(score.values())
    best = sorted(s for s, v in score.items() if v == top)
    if bent:
        return sorted(best, key=lambda s: _iroll(m, "wrong", s))[0]
    return best[0] if len(best) == 1 and top >= 2 else ""


def _and_list(names):
    """'A', 'A and B', 'A, B and C' (a name list read aloud, never a bare comma list)."""
    names = [n for n in names if n]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _inq_facts(conn, tr, clues, suspect, officer):
    """The report's sentences: ONLY the DYN_FIND_* constants (prompt law), names by word.tok."""
    import dialogue_dynamic_ext as ddx
    from db import finance_model as fm, finance_facts as ff, word
    t = word.tok
    out = []
    for c in clues:
        k = c["k"]
        if k == "unmask":
            continue            # weighs toward the conclusion only; the witness could not name him
        if k == "present":
            row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name",
                       {"i": tr.get("room") or tr.get("place") or ""})
            pnm = (row[0] if row and row[0] else "") or c.get("t") or ""
            if c.get("r") == "alibi" and c.get("c"):
                out.append(f"{_and_list([t(x) for x in c['c']])} had no business near {pnm or 'the place'} at that hour, yet was placed there.")
            elif pnm:
                out.append(ddx.fill(ddx.DYN_FIND_PRESENT, who=_and_list([t(x) for x in c["c"]]),
                                    place=pnm))
        elif k == "record":
            rec = tr.get("record") or {}
            if rec.get("mode") == "booked_as" and c.get("led"):
                led = _one(conn, "MATCH (l:LedgerNode {id: $i}) RETURN l.day, l.lines", {"i": c["led"][0]})
                try:
                    line = (json.loads(led[1] or "[]") or [{}])[0] if led else {}
                except (TypeError, ValueError, IndexError):
                    line = {}
                if isinstance(line, dict) and line.get("label") and line.get("by"):
                    out.append(ddx.fill(ddx.DYN_FIND_RECORD_BOOKED,
                                        entered=fm.fmt_lsd(int(rec.get("entered") or 0)),
                                        when=ff._fmt_day(led[0]), label=str(line["label"]),
                                        by=t(str(line["by"]))))
            elif rec.get("entered") is not None and rec.get("real") is not None:
                out.append(ddx.fill(ddx.DYN_FIND_RECORD_SHORT, entered=fm.fmt_lsd(int(rec["entered"])),
                                    real=fm.fmt_lsd(int(rec["real"]))))
        elif k == "keys":
            out.append(ddx.fill(ddx.DYN_FIND_KEYS, who=_and_list([t(x) for x in c["c"]])))
        elif k == "witness":
            out.append(ddx.fill(ddx.DYN_FIND_WITNESS, witness=t(c["r"]), doer=t(c["c"][0])))
        elif k == "witness_unknown":
            out.append(ddx.fill(ddx.DYN_FIND_WITNESS_UNKNOWN, witness=t(c["r"]),
                                descriptor=c.get("t") or "a stranger"))
        elif k == "silent":
            out.append(ddx.fill(ddx.DYN_FIND_SILENT, witness=t(c["r"])))
        elif k == "laundry" and c.get("c"):
            out.append(ddx.fill(ddx.DYN_FIND_LAUNDRY, who=_and_list([t(x) for x in c["c"]])))
        elif k == "witchcraft" and c.get("c"):
            out.append(ddx.fill(ddx.DYN_FIND_WITCHCRAFT, item=c.get("t") or "witching goods",
                                who=_and_list([t(x) for x in c["c"]])))
        elif k == "item":
            if c.get("c"):
                out.append(ddx.fill(ddx.DYN_FIND_ITEM, item=c.get("t") or "a thing", owner=t(c["c"][0])))
            else:
                out.append(f"{c.get('t') or 'A thing'} tied to the matter was found put away.")
        elif k == "box" and c.get("c"):
            pence = int(c["r"]) if str(c.get("r") or "").isdigit() else 0
            out.append(ddx.fill(ddx.DYN_FIND_BOX, owner=t(c["c"][0]),
                                coin=fm.fmt_lsd(pence) if pence > 0 else "nothing"))
        elif k == "hidden_tally" and c.get("c"):
            out.append(f"A private tally ({c.get('t') or 'hidden accounts'}) was found in the keeping of {_and_list([t(x) for x in c['c']])}.")
        elif k == "quarrel" and c.get("c"):
            out.append(f"Word in the household links {_and_list([t(x) for x in c['c']])} to a recent quarrel or grudge with the dead.")
        elif k == "poison_lead" and c.get("c"):
            if c.get("r") == "cupbearer":
                out.append(f"Household service places {_and_list([t(x) for x in c['c']])} closest to the cup and table.")
            else:
                out.append(f"Inquiry notes {_and_list([t(x) for x in c['c']])} among those with access to herbs or apothecary wares.")
    out = out[:INQUIRE_FACTS_CAP - 1]      # the conclusion is never the sentence that is cut
    out.append(ddx.fill(ddx.DYN_FIND_SUSPECT, officer=t(officer), suspect=t(suspect)) if suspect
               else ddx.fill(ddx.DYN_FIND_NO_SUSPECT, officer=t(officer)))
    return out


def _inq_tale(conn, m, case, d, did, officer, lord, day, no_trail=False):
    """THE TELLERS TRACED (cases C5g-2b; made symmetric by crime-flow A1.7): for EVERY inquiry, tale or
    true deed alike, the officer traces the word back teller by teller (KNOWS_DEED.source, at most 8
    links, from the man who brought it) to its FIRST TELLER - the holder who had it from no one. Never
    d.rumour / rumour_by / rumour_origin: the maker of a tale is only "the first who told it", exactly
    as the eyewitness of a true deed is, and only questioning can crack him. `no_trail` (the caller:
    no case_trail and no clue found) adds the `no_trail` finding first. One keyed roll: p = 0.55 +
    intrigue/200 - 0.08*hops - 0.15 if the first teller is deceitful (0.15..0.9). Success -> `origin`
    (the first teller); failure -> `origin_lost` (the farthest teller reached short of him). A bent
    officer (_inq_bend, the same die) withholds the origin. No slander is minted and nothing is marked
    exposed here (it read truth): the lord judges. -> (items, facts, named)."""
    import dialogue_dynamic_ext as ddx
    from db import deeds, word
    t = word.tok
    items = [{"k": "no_trail", "c": [], "r": "", "by": officer, "d": day}] if no_trail else []
    facts = [ddx.DYN_FIND_NO_TRAIL] if no_trail else []
    named = set()
    srcs, vias = {}, {}
    if deeds.has_word_cols(conn):
        for cid, src, via in _rows(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                                         "RETURN c.id, coalesce(r.source, ''), coalesce(r.via, '') "
                                         "ORDER BY c.id", {"d": did}):
            srcs[cid], vias[cid] = src or "", via or ""
    # crime-flow FR2 [1]: the walk starts from the LORD'S OWN TELLING (who told him) or the accuser -
    # never from "the first holder by id": a secret doer holds his deed (via 'did', no source) and,
    # sorting first, was named the first teller with certainty - a whodunnit solved by an id sort.
    # A 'did' holder is never the start; he is the first teller only when someone's recorded source
    # is him (he really told it). No start -> no origin finding.
    start = str(case.get("accuser_id") or ((case.get("detail_obj") or {}).get("inquiry") or {}).get("by") or "")
    if not start or start == lord or start not in srcs:
        start = srcs.get(lord, "") or ""
    # crime-flow FR8b (C5): a 'did' holder stays hidden only if he told NO ONE and did not bring it
    # (a secret doer); the maker of a tale who brought or told it is traced like any teller - the
    # 'did' via must not part a tale from a true deed's telling.
    if not start or start not in srcs or start == lord or (
            vias.get(start) == "did" and start != str(case.get("accuser_id") or "")
            and start not in set(srcs.values())):
        return items, facts, named
    walk, cur = [], start
    while cur and cur in srcs and cur not in walk and len(walk) < 9:
        walk.append(cur)
        cur = srcs.get(cur, "")
    maker = walk[-1] if walk else ""          # the first teller: had it from no one he holds it from
    if not maker or maker in (lord, officer):
        return items, facts, named
    chain = [c for c in walk[:-1] if c not in (lord, officer)]
    hops = len(chain)
    p = 0.55 + _skill(conn, officer, "intrigue") / 200.0 - 0.08 * hops \
        - (0.15 if "deceitful" in _traits_of(conn, maker) else 0.0)
    p = max(0.15, min(0.9, p))
    found = (not chain) or _iroll(m, "tale", case["id"], officer) < p
    if found:
        kept, bent = _inq_bend(conn, m, did, [{"k": "origin", "c": [maker], "direct": True}],
                               [maker], officer, lord)
        if bent and not kept:
            return items, facts, named          # he leaves the maker out, as he leaves out any clue
        items.append({"k": "origin", "c": [maker], "r": "", "by": officer, "d": day})
        facts.append(ddx.fill(ddx.DYN_FIND_ORIGIN, who=t(maker)))
        named.add(maker)
    else:
        tell = chain[int(_iroll(m, "reach", case["id"], officer) * len(chain))]
        items.append({"k": "origin_lost", "c": [tell], "r": "", "by": officer, "d": day})
        facts.append(ddx.fill(ddx.DYN_FIND_ORIGIN_LOST, who=t(tell)))
        named.add(tell)
    return items, facts, named


def _resolve_inquire(conn, state, m, day):
    """Settle an `inquire` on its due day: work the trail (_inq_clues), bend it if he is conflicted
    (_inq_bend), name a suspect, write the findings to the case (je.add_findings), carry the facts
    home by word (bearer = the officer, no deed id: the lord learns nothing but what is told),
    and let the officer learn what he honestly found (R7). -> the outcome word."""
    from db import justice_engine as je, deeds, case_trail, word
    lord, officer = m["owner_pid"], m["officer_cid"]
    case = je.case_of(conn, m.get("case_id") or "")
    did = (case or {}).get("deed_id") or ""
    d = deeds.get(conn, did) if did else None
    if not case or not d or case["state"] != "inquiry":
        m["state"], m["result"] = "moot", "no such inquiry"
        return "moot"
    tr = case_trail.trail_of(conn, did)
    cast = deeds.involved(conn, did)
    doers = sorted({c for c, r in cast if r in deeds.DOER_ROLES})
    if d.get("kind") == "pledged":      # a pledged deed's inquiry never names the hidden ringleader
        from db import plots as _plots
        doers = sorted(_plots.exposed_doers_of_deed(conn, d, cast))
    victims = sorted({c for c, r in cast if r == "victim"} | {case.get("victim_id") or ""} - {""})
    _guard("leftover question", _inq_leftover, conn, m, day)    # C7b: a question still unasked is answered by the dice
    honest = _inq_clues(conn, m, day, did, tr, doers, officer, lord,
                        prior=_guard("prior", _inq_prior, state, m, case) or {}, case=case)
    clues, bent = _inq_bend(conn, m, did, honest, doers, officer, lord, case=case)
    minute = int(day) * 1440 + 600
    _cu_res = None
    if tr.get("spec") == "found_slain" or isinstance((case.get("detail_obj") or {}).get("cover_lead"), dict):
        from db import cover_up as _cu_ri
        _cu_pair = _guard("cover_up resolve", _cu_ri.apply_inquire_resolution, conn, lord, case, officer, clues, doers, day, minute)
        if _cu_pair:
            clues, _cu_res = _cu_pair
            if _cu_res.get("bend_lord"):
                bent = True
    _bo_rec = (case.get("detail_obj") or {}).get("bribed_officer")
    _bo_for = _bo_rec.get("for") if (isinstance(_bo_rec, dict) and _bo_rec.get("by") == officer and _bo_rec.get("for")) else ""
    _bent_prot = sorted(set(doers) | ({_bo_for} if _bo_for else set())) if bent else doers
    heard_all = _guard("heard honest", _inq_heard_scores, m, tr, doers, False) or {}
    _inq_hold(m, _bent_prot, bent)              # a bent officer keeps what names his friend/briber out of report and lord
    heard_kept = (_guard("heard kept", _inq_heard_scores, m, tr, _bent_prot, bent) or {}) if bent else heard_all
    suspect = _inq_suspect(conn, m, clues, _bent_prot, officer, lord, victims, bent, extra=heard_kept)
    if _bo_for and suspect == _bo_for:
        suspect = ""
    items = [{"k": c["k"], "c": c["c"], "r": c["r"], "by": officer, "d": day, "t": c.get("t")}
             for c in clues]
    # the tellers traced back, tale or true deed alike (crime-flow A1.7: a branch on d.rumour was an
    # oracle); "nothing bears it out" whenever he found nothing. FR11 N2: never on `tr` - a true deed
    # always lays a trail and a tale never does, so "no trail AND no clue" told the two apart.
    no_trail = not clues
    t_items, tale_facts, tale_named = (_guard("tellers", _inq_tale, conn, m, case, d, did, officer,
                                              lord, day, no_trail=no_trail) or ([], [], set()))
    items += t_items
    if suspect:
        items.append({"k": "suspect", "c": [suspect], "r": "", "by": officer, "d": day})
    # R7: what HE learns is judged on the honest clues, whatever he chose to say.
    honest_suspect = suspect if not bent else \
        _inq_suspect(conn, m, honest, doers, officer, lord, victims, False, extra=heard_all)
    m["state"], m["result"] = "done", "found"      # terminal FIRST: a failed side effect never half-writes it
    _guard("findings", je.add_findings, conn, case["id"], items,
           [i for c in clues for i in (c.get("led") or ())])
    if _cu_res:
        from db import cover_up as _cu_rs
        _guard("cover_up save", _cu_rs.save_inquire_resolution, conn, case["id"], officer, day, _cu_res)
    # Zero-oracle lethal maleficia escalation: physical slow_poison/hex_poppet on an inquiry for a dead victim
    # opens a secular `poison` charge (for commoner OR noble) via witch_law.file_lethal_maleficia.
    _w_ev_ids = [c["r"] for c in clues if c.get("k") == "witchcraft" and c.get("r")]
    if _w_ev_ids and victims and case.get("crime") != "poison":
        _dead_v = next((v for v in victims if not _alive(conn, v)), "")
        _w_holders = [x for c in clues if c.get("k") == "witchcraft" for x in (c.get("c") or ())
                      if x not in (lord, officer) and x not in victims and _alive(conn, x)]
        _acc_id = str(case.get("accused_id") or "")
        _mal_sus = suspect or (_acc_id if _acc_id in _w_holders else (_w_holders[0] if len(set(_w_holders)) == 1 else ""))
        if _dead_v and _mal_sus:
            from db import witch_law as _wl_om
            if not _wl_om._has_open_poison_case(conn, _mal_sus, _dead_v):
                _guard("lethal maleficia", _wl_om.file_lethal_maleficia, conn,
                       lord or officer, _mal_sus, _dead_v,
                       case.get("county_id") or d.get("county_id") or "", _w_ev_ids, minute)
    facts = _inq_facts(conn, tr, clues, suspect, officer)
    if tale_facts:      # the conclusion stays the last sentence and is never cut
        facts = (facts[:-1] + tale_facts)[-(INQUIRE_FACTS_CAP - 1):] + facts[-1:] if not no_trail \
            else tale_facts + facts[-1:]
    origin = (word.seat_of(conn, lord) or _fort_of(conn, officer) or d.get("fort_id")
              or d.get("place_id") or "")
    named = {officer} | ({suspect} if suspect else set()) | tale_named
    for c in clues:             # only souls the report NAMES: a bare 'unmask' or short record names no one
        if c["k"] == "unmask" or (c["k"] == "record" and c["r"] != "booked_as"):
            continue
        named |= set(c["c"])
        if c["k"] in ("witness", "witness_unknown", "silent") and c.get("r"):
            named.add(c["r"])
    # crime-flow C1: the report carries its case (and the deed, ONLY when the lord already holds it,
    # so his edge and the case are linked: a deed id he does not hold would teach him the deed - and
    # maybe its hidden doer - by the word, not the report). Never his belief: that is his own note.
    _held = bool(did and _one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) "
                                    "RETURN d.id", {"c": lord, "d": did}))
    m["word_id"] = _guard("report", word.send_word, conn, facts=facts,
           subjects=[officer] + sorted(named - {officer}),
           origin_id=origin, scope=word.HOUSEHOLD, kind="inquire", bearer=officer,
           at_minute=minute, deed_id=did if _held else None, case_ids=[case["id"]])
    if officer not in doers and honest and not (_cu_res and _cu_res.get("uncovered")):          # R7: a doer-officer already holds 'did'
        via = "evidence" if (honest_suspect and honest_suspect in doers) else "pieced_unknown"
        _guard("officer learns", deeds.learn, conn, officer, did, via, minute, feel=False, queue=False)
    if lord == _player_id(conn):
        from db import skills as _sk
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": officer})
        have = {str(r).strip().lower() for r in ((row[0] if row else None) or [])}
        for seat in SEATS:      # the actual seat (the captain, the faith's chaplain title included)
            sk = _sk.SEAT_SKILL.get(seat)
            if sk and have & _seat_tokens(conn, lord, seat):
                _guard("officer skill", _learn, conn, lord, officer, (sk,), "mission")
                break
    return "found"


# ---------------------------------------------------------------------------
# CASES C7b: THE INVESTIGATOR AS DETECTIVE. On each running day the officer picks the next lead from his
# board (the mission record: leads / asked / heard), walks to him (idle_engine's search) and questions
# him: a voiced scene when the lord is by, the DICE otherwise - both record a `testified` deed with
# the officer as hearer and add the soul to detail.asked. The report weighs what he heard.
# ---------------------------------------------------------------------------

INQ_LEADS_CAP = 10
INQ_HEARD_CAP = 8
_IHINT = {"conn": 0, "n": None, "at": -999, "hour": -1}
_INQ_WALKING = set()        # mission ids whose question walk has begun this run
QUESTIONING = set()         # officers with a question pending: idle_engine._league_pick leaves them be


def _board(m):
    return m.setdefault("board", {"leads": [], "asked": [], "heard": []})


def inquire_leads(conn, m, case, tr, officer, lord):
    """The souls worth asking, each with the topic that fits: [{c, t, w}]. Witnesses (saw / saw_unknown),
    keyholders (the public custody), the record's keepers; never the lord or himself. Only topics
    the case's trail can answer (testimony.topics_for)."""
    from db import testimony
    topics = {t["id"] for t in testimony.topics_for(conn, case)}
    out, seen = [], {officer, lord, ""}

    def add(c, t, why):
        if c not in seen and t in topics:
            seen.add(c)
            out.append({"c": c, "t": t, "w": why})
    for w, _via, _h, _how in _inq_witnesses(conn, case.get("deed_id") or ""):
        add(w, "what_saw", "witness")
    means = tr.get("means") or {}
    keyed = means["office_holders"] if "office_holders" in means else means.get("holders")
    if means.get("kind") == "chest":
        for c in keyed or ():
            add(c, "keys", "keyholder")
    for c in (tr.get("record") or {}).get("known_by") or ():
        add(c, "the_record", "record")
    # the trail's present roster (an unwitnessed theft, a found-slain murder still has souls who were by):
    # whereabouts, else who_with; a keyed shuffle so the order is the mission's own
    pt = "whereabouts" if "whereabouts" in topics else "who_with"
    for c in sorted((str(x) for x in (tr.get("present") or ()) if x), key=lambda x: _iroll(m, "lead", x)):
        add(c, pt, "present")
    return out[:INQ_LEADS_CAP]


def _inq_live_here(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(r:LocationNode) "
                     "WHERE coalesce(c.is_dead, false) = false RETURN r.id", {"c": cid})
    return bool(row and row[0])


def _inq_question_day(conn, m, day, state=None):
    """The day's question: settle yesterday's if the walk never met him, build the board on the first
    day, pick the next lead (keyed, never one already asked, one on the map, and never one another
    officer takes the same day: `state` names the other missions) -> sets m['q']."""
    from db import justice_engine as je, case_trail
    q = m.get("q")
    if q and int(q.get("d") or -1) == int(day):
        return None
    _inq_leftover(conn, m, day)
    case = je.case_of(conn, m.get("case_id") or "")
    if not case or case.get("state") != "inquiry":
        return None
    b = _board(m)
    if not b.get("built"):
        b["built"] = 1
        b["leads"] = inquire_leads(conn, m, case, case_trail.trail_of(conn, case.get("deed_id") or ""),
                                   m["officer_cid"], m["owner_pid"])
    taken = {(x.get("q") or {}).get("c") for x in (_missions(state) if state else ())
             if x is not m and x.get("kind") == "inquire" and x.get("state") in ACTIVE
             and int((x.get("q") or {}).get("d") or -1) == int(day)}
    todo = sorted((l for l in b["leads"] if l["c"] not in b["asked"] and l["c"] not in taken),
                  key=lambda l: _iroll(m, "lead", l["c"]))
    for lead in todo:
        if _inq_live_here(conn, lead["c"]):
            m["q"] = {"c": lead["c"], "t": lead["t"], "d": int(day)}
            _IHINT["hour"] = -1          # the pump looks again at once
            return lead
    return None


def _inq_mark_asked(conn, m, cid):
    from db import justice_engine as je
    b = _board(m)
    if cid not in b["asked"]:
        b["asked"].append(cid)
    je.note_asked(conn, m.get("case_id") or "", cid)


def _inq_pick(conn, m, case, opts, cid, topic):
    """The option the soul would give the officer, as he would: a doer on a public topic (keys / the
    record) states his true public hold, else his prepared cover, else a denial / 'don't know'; a soul
    BOUGHT to swear gives his bought sighting; a HUSHED soul keeps the hush (his cover, else 'dont_know':
    only the lord's pressing breaks it); an honest soul gives his truest hold, else 'dont_know'. A
    prepared cover is an option whose id starts 'cover' (a C7a alibi is the same kind an honest claim is).
    Only what the menu offered; a keyed die decides the ties."""
    if not opts:
        return None
    from db import testimony
    did = (case or {}).get("deed_id") or ""
    covers = [o for o in opts if str(o.get("id") or "").startswith("cover") or o["kind"] == "cover"]
    r = _iroll(m, "ans", cid, topic)

    def pick(lst):
        return lst[int(r * len(lst)) % len(lst)]
    if any(o["kind"] == "confess" for o in opts):
        if topic in ("keys", "the_record"):
            pub = [o for o in opts if o["kind"] not in ("dont_know", "deny", "refuse", "confess")
                   and o not in covers]
            if pub:
                return pub[0]
        if covers:
            return pick(covers)
        pool = [o for o in opts if o["kind"] == ("deny" if r < 0.5 else "dont_know")] \
            or [o for o in opts if o["kind"] in ("deny", "dont_know")]
        return (pool or opts)[0]
    if topic == "what_saw" and testimony._bought(case, cid, conn):
        bought = [o for o in opts if o["kind"] == "saw"]
        if bought:
            return bought[0]
    if testimony._held(conn, cid, did).get("hush"):
        return pick(covers) if covers else next((o for o in opts if o["kind"] == "dont_know"), opts[0])
    if covers:
        return pick(covers)
    real = [o for o in opts if o["kind"] not in ("dont_know", "deny", "refuse", "cover", "confess")]
    return (real or [o for o in opts if o["kind"] == "dont_know"] or opts)[0]


def _inq_dice(conn, m, q, day):
    """The question on the dice: the soul answers from his state's menu, the answer recorded as a
    `testified` deed the officer HEARD, and he joins detail.asked. -> the option, or None."""
    from db import testimony, justice_engine as je
    q["done"] = 1
    cid, topic = q["c"], q["t"]
    case = je.case_of(conn, m.get("case_id") or "")
    if not case:
        return None
    _inq_mark_asked(conn, m, cid)
    opt = _inq_pick(conn, m, case, testimony.menu(conn, cid, case, topic), cid, topic)
    if opt is None:
        return None
    did = testimony.record(conn, cid, case, topic, opt, ears=(m["officer_cid"],))
    note_heard(conn, m, cid, topic, opt, did, case=case)
    return opt


def _inq_leftover(conn, m, day):
    q = m.get("q")
    if q and not q.get("done"):
        _INQ_WALKING.discard(m.get("id"))
        QUESTIONING.discard(m.get("officer_cid"))
        _inq_dice(conn, m, q, day)


def note_heard(conn, m, cid, topic, opt, did, case=None):
    """The board gains what was heard {c, t, k, r, deed}; a soul NAMED in the claim becomes a lead
    (whereabouts, else who_with). Mutates the mission; the caller saves the state."""
    from db import testimony, justice_engine as je
    b = _board(m)
    r = opt.get("refs") or {}
    names = [c for k in ("who", "doer") for c in (r.get(k) or ()) if c]
    b["heard"].append({"c": cid, "t": topic, "k": opt.get("kind") or "", "r": names[:4], "deed": did or ""})
    del b["heard"][:-INQ_HEARD_CAP]
    case = case or je.case_of(conn, m.get("case_id") or "")
    topics = [t["id"] for t in testimony.topics_for(conn, case)] if case else []
    t = next((x for x in ("whereabouts", "who_with") if x in topics), "")
    have = {l["c"] for l in b["leads"]}
    for c in names:
        if t and c not in have and c not in (m["owner_pid"], m["officer_cid"]) \
                and len(b["leads"]) < INQ_LEADS_CAP + 4:
            b["leads"].append({"c": c, "t": t, "w": "named"})
            have.add(c)


def _inq_names_doer(h, doers):
    return any(c in doers for c in h.get("r") or ()) or (h.get("k") == "confess" and h.get("c") in doers)


def _inq_hold(m, doers, bent):
    """A bent officer protecting a doer keeps every heard claim that names him out of the report AND
    out of what the lord is taught."""
    if bent:
        for h in _board(m)["heard"]:
            if _inq_names_doer(h, doers):
                h["hold"] = 1


def _inq_heard_scores(m, tr, doers, bent):
    """What the heard claims add to the suspect score: +2 to a soul a heard `saw` names, +1 to a soul
    two heard claims gainsay each other about (an `elsewhere` against a `saw` / `with` naming him or
    the roster placing him there). A bent officer leaves out the claims that name a doer."""
    heard = [h for h in _board(m)["heard"] if not (bent and _inq_names_doer(h, doers))]
    score = {}
    for h in heard:
        if h.get("k") == "saw":
            for c in h.get("r") or ():
                score[c] = score.get(c, 0) + 2
    placed = {c for h in heard if h.get("k") in ("saw", "with") for c in h.get("r") or ()} \
        | {h["c"] for h in heard if h.get("k") == "at"} | set(tr.get("present") or ())
    for h in heard:
        if h.get("k") == "elsewhere" and h["c"] in placed:
            score[h["c"]] = score.get(h["c"], 0) + 1
    return score


def pending_questions(conn, now_min):
    """[(mission id, officer, target, topic)] questions awaiting their walk (idle pump, once a game hour
    while an inquiry runs, once a day while none does). Rebuilds QUESTIONING."""
    hour = int(now_min) // 60
    if _IHINT["conn"] == id(conn) and (_IHINT["hour"] == hour or (
            _IHINT["n"] == 0 and 0 <= hour - _IHINT["at"] < 24)):
        return []
    st = _fe()._load_state(conn)
    act = [m for m in _missions(st) if m.get("kind") == "inquire" and m.get("state") in ACTIVE]
    _IHINT.update(conn=id(conn), n=len(act), at=hour, hour=hour)
    QUESTIONING.clear()
    out = []
    for m in act:
        q = m.get("q")
        if q and not q.get("done"):
            QUESTIONING.add(m["officer_cid"])
            if m["id"] not in _INQ_WALKING:
                out.append((m["id"], m["officer_cid"], q["c"], q["t"]))
    return out


def walk_begun(mid):
    _INQ_WALKING.add(mid)


def _inq_lord_near(conn, room, soul, lord, locations):
    """Is the lord near enough to hear this questioning? npc_scene._player_sees' own rule: indoors, in that
    room; on a street or estate, within the street's earshot of the soul by where the street draws them."""
    if not room or (locations or {}).get(lord) != room:
        return False
    try:
        from db import npc_scene
        town = npc_scene._street_town(conn, {"room": room})
        if town is None:
            return True
        lord_spot, spots = npc_scene.street_spots(conn, town, [soul], lord, locations)
        return lord_spot is not None and npc_scene._within(lord_spot, spots.get(soul))
    except Exception as exc:
        print(f"[inquire] lord-near check skipped: {exc}")
        return False


def _open_question_scene(conn, fort_id, m, q, room, now_min, locations, player_id, roster):
    """The voiced questioning: tone 'question' (two turns each, one answer), opened at the souls' current
    spots (the lord is near), no date dressing, never over a talk or a parley either soul is in."""
    from db import npc_scene
    off, soul = m["officer_cid"], q["c"]
    if npc_scene.live():
        return False
    try:
        import sys
        import time
        from db import idle_engine as _ie
        _mm = sys.modules.get("main")
        busy = set(getattr(_mm, "active_parley_members", None) or []) \
            | {c for c, dl in dict(getattr(_ie, "_hailed", None) or {}).items() if dl > time.monotonic()}   # a dict cid -> deadline (A1.9: list(...).items() raised)
        if off in busy or soul in busy or off in npc_scene.busy_cids() or soul in npc_scene.busy_cids():
            return False
    except Exception as exc:
        print(f"[inquire] busy check skipped: {exc}")
    by = {r["cid"]: r for r in roster or ()}
    a = by.get(off) or {"cid": off, "name": _name(conn, off)}
    b = by.get(soul) or {"cid": soul, "name": _name(conn, soul)}
    ctx = {"mid": m["id"], "case_id": m.get("case_id") or "", "topic": q["t"], "witness": soul,
           "officer": off, "lord": m["owner_pid"], "ears": [off]}
    return bool(npc_scene.open_scene(conn, fort_id, a, b, room, now_min, tone="question",
                                     locations=locations, question_ctx=ctx, no_date=True))


def question_met(conn, mid, locations, player_id, now_min, fort_id="", roster=()):
    """The officer has reached the soul he means to question. The lord by (in the room or within
    earshot), the background slot free and no question scene yet today -> a voiced scene; else the
    dice. -> 'scene' | 'dice' | 'gone'. Fail-soft."""
    fe = _fe()
    st = fe._load_state(conn)
    m = next((x for x in _missions(st) if x.get("id") == mid), None)
    q = (m or {}).get("q")
    if not m or not q or q.get("done") or m.get("state") not in ACTIVE:
        return "gone"
    _INQ_WALKING.discard(mid)
    QUESTIONING.discard(m["officer_cid"])
    day, soul = int(now_min) // 1440, q["c"]
    room, how = (locations or {}).get(soul), "dice"
    if (room and m["owner_pid"] == player_id and st.get("inq_scene_day") != day
            and _inq_lord_near(conn, room, soul, m["owner_pid"], locations)):
        if _guard("question scene", _open_question_scene, conn, fort_id, m, q, room, now_min,
                  locations, player_id, roster):
            how = "scene"
            st["inq_scene_day"] = day
            q["done"] = 1
            _guard("asked", _inq_mark_asked, conn, m, soul)
    if how == "dice":
        _guard("question dice", _inq_dice, conn, m, q, day)
        q["done"] = 1
    fe._save_state(conn, st)
    return how


def walk_failed(conn, mid, now_min):
    """A question walk that never began (the soul or the officer off the map, no hunt could start): the
    day's question is settled on the dice and its walk state cleared. Fail-soft."""
    fe = _fe()
    st = fe._load_state(conn)
    m = next((x for x in _missions(st) if x.get("id") == mid), None)
    q = (m or {}).get("q")
    _INQ_WALKING.discard(mid)
    if not m or not q or q.get("done") or m.get("state") not in ACTIVE:
        return False
    QUESTIONING.discard(m["officer_cid"])
    _guard("question dice", _inq_dice, conn, m, q, int(now_min) // 1440)
    q["done"] = 1
    fe._save_state(conn, st)
    return True


def note_scene_heard(conn, mid, cid, topic, opt, did):
    """A voiced scene's testimony, recorded by parley_turn: onto the officer's board."""
    fe = _fe()
    st = fe._load_state(conn)
    m = next((x for x in _missions(st) if x.get("id") == mid), None)
    if not m:
        return False
    note_heard(conn, m, cid, topic, opt, did)
    fe._save_state(conn, st)
    return True


def teach_lord_heard(conn, m, lord, minute):
    """Once the report reached the lord: he learns (told, the officer the source) the testified deeds the
    officer heard that the bend did not hold back. Once per mission. -> n taught."""
    from db import deeds
    n = 0
    for h in _board(m).get("heard") or ():
        if h.get("deed") and not h.get("hold"):
            if deeds.learn(conn, lord, h["deed"], "told", minute, source=m["officer_cid"],
                           feel=False, queue=False):
                n += 1
    m["taught"] = 1
    return n


def teach_on_delivery(conn, ev_id, lord, minute):
    """word's delivery of an `inquire` report (the bearer told it, or the letter was read): the testimony
    its mission heard is taught to the lord with it, marked as the officer's report. Once. -> n taught."""
    fe = _fe()
    st = fe._load_state(conn)
    n = 0
    for m in _missions(st):
        if (m.get("kind") == "inquire" and m.get("word_id") == ev_id and m.get("owner_pid") == lord
                and not m.get("taught") and _board(m).get("heard")):
            n += teach_lord_heard(conn, m, lord, minute)
            fe._save_state(conn, st)
    return n


def investigate_plot_p(conn, spy_cid, ruler_cid, plot, members):
    """A day's chance that the spymaster's sweep turns up one deed of this
    plot: his intrigue against the leader's, a loose mouth for each plotter
    beyond the leader, a plot kept less secret, a suspicious lord or a subtle
    spymaster; a spymaster who despises his lord soft-pedals it."""
    s_spy = _skill(conn, spy_cid, "intrigue")
    s_lead = _skill(conn, plot.get("leader_id") or "", "intrigue")
    extra_mouths = max(0, len(members or ()) - 1)
    sec = int(plot.get("secrecy") if plot.get("secrecy") is not None else 80)
    p = (INVESTIGATE_BASE_P + (s_spy - s_lead) / INVESTIGATE_SKILL_DIV
         + extra_mouths * INVESTIGATE_MOUTH_BONUS
         + (80 - sec) / INVESTIGATE_SECRECY_DIV)
    r_traits = _traits_of(conn, ruler_cid) if ruler_cid else set()
    s_traits = _traits_of(conn, spy_cid) if spy_cid else set()
    if "paranoid" in r_traits or s_traits & {"schemer", "genius", "intelligent"}:
        p += INVESTIGATE_TRAIT_BONUS
    if _rel(conn, spy_cid, ruler_cid, "opinion") < BETRAY_OPINION:
        p *= 0.25
    return round(max(INVESTIGATE_P_MIN, min(INVESTIGATE_P_MAX, p)), 5)


def _secret_plots_afoot(conn):
    """Is any plot in the world still secret? (one count: the sweep's day
    costs nothing while there is nothing to find)."""
    from db import plots
    if not plots._has_plot_schema(conn):
        return False
    row = _one(conn, "MATCH (p:PlotNode) WHERE p.state IN ['brewing', 'ripe'] "
                     "AND coalesce(p.secrecy, 0) > 0 RETURN count(p)")
    return bool(row and row[0])


def _sweep_one_day(conn, m, day, pid_player, out):
    """One day of an investigate_court sweep: at most ONE plot deed found. The
    roll is keyed on (mission, plot, day), so N daily passes and one N-day
    catch-up give the same finds. The find reaches the lord only as WORD (a
    soul at his door, else a letter) - never a KNOWS_DEED written onto him."""
    from db import deeds, plots, word
    from db import deed_witness
    spy, pid = m["officer_cid"], m["owner_pid"]
    fort = _seat_fort(conn, pid)
    reported = m.setdefault("reported_deeds", [])
    for entry in plots.undiscovered_plot_deeds(conn, pid, court_id=fort,
                                               exclude_member_cid=spy):
        deed_ids = [d for d in entry["deed_ids"] if d not in reported]
        if not deed_ids:
            continue
        plot = entry["plot"]
        p_day = investigate_plot_p(conn, spy, pid, plot, entry["members"])
        if h01(f"inv_court|{m['id']}|{plot['id']}|{day}") >= p_day:
            continue
        did = deed_ids[0]
        reported.append(did)
        minute = int(day) * 1440 + 540
        deed = deeds.get(conn, did)
        if not deed:
            continue
        deeds.learn(conn, spy, did, "evidence", minute, feel=False, queue=False)
        if pid == pid_player:
            exposed = plots.exposed_doers_of_deed(conn, deed)
            clause = deed_witness.describe(deed, conn, exposed)
            plot_cases = []
            try:        # CASES C8: the found plot is a matter on the docket (crime treason, from its deed)
                # AT HOME ONLY: a plot of the lord's own court / counties; a foreign court's plot
                # that merely targets him stays a report (no inquiry he has no ground to work)
                from db import justice_engine as je, rumours
                _cc = str(plot.get("court_id") or "")
                if _cc and (_cc == fort or deeds.county_of_place(conn, _cc) in
                            set(rumours._player_counties(conn) or ())):
                    opened = je.open_inquiry(conn, did, investigator_cid="", opened_by="", minute=minute)
                    if opened.get("ok"):
                        plot_cases = [opened["case_id"]]
            except Exception as exc:
                print(f"[missions] plot inquiry skipped: {exc}")
            word.send_word(
                conn, facts=[f"{word.tok(spy)} has found out that {clause}."],
                subjects=[spy] + exposed, origin_id=fort,
                scope=word.HOUSEHOLD, kind="spymaster_find", bearer=spy,
                urgent=True, at_minute=minute, deed_id=did,
                belief={did: "certain"}, case_ids=plot_cases)
        else:
            deeds.learn(conn, pid, did, "told", minute, source=spy,
                        belief="certain", queue=False)
            from db import dungeon
            counter = getattr(dungeon, "npc_ruler_counterplay", None)
            if counter:
                _guard("ruler counterplay", counter, conn, pid, did,
                       day=day, minute=minute)
        out["events"].append({"kind": "investigate_find", "mission": m["id"],
                              "owner_pid": pid, "officer_cid": spy,
                              "plot_id": plot["id"], "deed_id": did, "day": day})
        return


def _step_investigate_court(conn, m, day, pid_player, out, afoot=None):
    """Every day of the sweep not yet worked, up to `day` or the due day: a
    jump of N days works the same N days as N daily passes."""
    last = int(m.get("swept_day") if m.get("swept_day") is not None
               else int(m.get("started_day") or day))
    upto = min(int(day), int(m.get("due_day") or day))
    if upto <= last:
        return
    m["swept_day"] = upto
    if afoot is not None and not afoot:
        return
    for d in range(last + 1, upto + 1):
        _sweep_one_day(conn, m, d, pid_player, out)


def _spy_daily(conn, state, day, pid_player, out):
    from db import spy_staff
    return spy_staff.daily_step(conn, state, day, pid_player, out)


def daily_step(conn, state, day_ord):
    """Settle every running mission whose due day has come, turn the recalled
    for home, the weekly watch at the lord's court, the AI's monthly missions
    and the council's standing duties. Rolls are keyed on the mission id and
    its due day (replay-safe). Mutates `state` — the caller saves it.
    -> {"tidings": [str], "events": [dict]}."""
    out = {"tidings": [], "events": []}
    day = int(day_ord)
    g = None
    afoot = None
    pid_player = _player_id(conn)
    for m in list(_missions(state)):
        st0 = m.get("state")
        if st0 not in ACTIVE:
            continue
        spec = MISSION_KINDS.get(m.get("kind"))
        if not spec:
            continue
        if m.get("kind") in HOME_KINDS:      # R3/R9: a home matter never loads the title graph
            name = ""
        else:
            if g is None:
                g = _graph(conn)
            name = _title_name(g, m.get("target_tid") or "")
        pid = m["owner_pid"]
        outcome = None
        if st0 == "recalling":
            if not _recall_arrived(conn, m, day):
                continue
            _turn_home(conn, m, day)
            outcome = "recalled"
        elif m["kind"] == "investigate_court":
            from db import dungeon
            if not _officer_holds(conn, pid, m["kind"], m["officer_cid"]) \
                    or dungeon.edge_of(conn, m["officer_cid"]):
                m["state"], m["result"] = "failed", "the officer was gone"
                outcome = "gone"
            else:
                if afoot is None:
                    afoot = bool(_guard("plots afoot", _secret_plots_afoot, conn))
                _guard("sweep", _step_investigate_court, conn, m, day,
                       pid_player, out, afoot)
                if day < int(m.get("due_day") or 0):
                    continue
                m["state"], m["result"] = "done", "sweep ended"
                outcome = "swept"
        elif m["kind"] == "search":
            gone = _guard("search liveness", _search_gone, conn, m)
            if gone:
                m["state"], m["result"] = gone[0], gone[1]
                outcome = gone[0]
            elif day < int(m.get("due_day") or 0):
                continue
            else:
                outcome = _guard("search", _resolve_search, conn, state, m, day)
                if outcome is None:
                    m["state"], m["result"] = "failed", "the search came to nothing"
        elif m["kind"] == "inquire":
            gone = _guard("inquiry liveness", _inquire_gone, conn, m)
            if gone:
                m["state"], m["result"] = gone[0], gone[1]
                outcome = gone[0]
            else:
                _stall_day = 0
                try:
                    from db import justice_engine as _je_st
                    _c_st = _je_st.case_of(conn, m.get("case_id") or "")
                    _det_st = (_c_st or {}).get("detail_obj") or {}
                    _bo_st = _det_st.get("bribed_officer") if isinstance(_det_st.get("bribed_officer"), dict) else {}
                    if _bo_st.get("by") == m.get("officer_cid"):
                        _stall_day = max(int((_det_st.get("inquiry") or {}).get("stalled_until_day") or 0),
                                         int(_bo_st.get("stalled_until_day") or 0))
                except Exception:
                    _stall_day = 0
                if _stall_day > int(m.get("due_day") or 0):
                    m["due_day"] = _stall_day
                if day < int(m.get("due_day") or 0):
                    _guard("question", _inq_question_day, conn, m, day, state)     # C7b: one question a day
                    continue
                outcome = _guard("inquiry", _resolve_inquire, conn, state, m, day)
                if outcome is None:          # one bad inquiry never stops the others
                    m["state"], m["result"] = "failed", "the inquiry came to nothing"
        elif m["kind"] in SOUL_KINDS:        # cases C6b: a watch / letters read (ends with its spymaster, EVERY day)
            outcome = _guard("watch", _step_soul_mission, conn, state, m, day)
            if outcome is None:
                continue
        elif day < int(m.get("due_day") or 0):
            if is_travel(m) and m.get("physical"):
                _at_court(conn, m, day)      # the road-less stay opens on time
            continue
        elif not _officer_holds(conn, pid, m["kind"], m["officer_cid"]):
            m["state"], m["result"] = "failed", "the officer was gone"
            outcome = "gone"
            if m.get("physical"):
                from db import noble_travel
                if _alive(conn, m["officer_cid"]):
                    _guard("road home", _send_home, conn, m, day)
                else:
                    _guard("drop errand", noble_travel.drop_errand, m["id"])
        elif m["kind"] == "look_into":
            outcome = _resolve_look_into(conn, state, m, day)
        elif is_travel(m):
            if not _at_court(conn, m, day):
                continue            # the road ran long: he works on arrival
            if m["kind"] in DOMESTIC_KINDS:
                from db import council_inspections as _ci_d
                outcome = _ci_d.resolve_domestic_inspection(conn, state, m, g, day, pid_player)
            else:
                outcome = _resolve_travel(conn, state, m, g, day, pid_player)
            _send_home(conn, m, day)
        else:
            outcome = _resolve_claim(conn, state, m, g, day)
        line = None
        if not m.get("ai") and outcome not in (None, "gone", "recalled"):
            line = _tiding(m["kind"], outcome, name, _pron(conn, m.get("officer_cid")))
            # Watching an officer complete a mission teaches the lord their
            # seat skill (bug 20261120-124102: newly hired councillors start
            # untried and prove themselves through service).
            from db import skills as _skills_m
            _osk = _skills_m.SEAT_SKILL.get(spec["role"])
            if _osk and pid == pid_player and m.get("officer_cid"):
                _guard("officer skill", _learn, conn, pid, m["officer_cid"],
                       (_osk,), "mission")
        elif m.get("ai") and outcome == "caught" and pid_player \
                and g["holder"].get(m["target_tid"]) == pid_player:
            line = _foreign_spy_line(conn, g, m, True)
        if line:
            _push_tiding(state, line)
            out["tidings"].append(line)
        out["events"].append({"kind": "mission_" + m["state"], "mission": m["id"],
                              "mission_kind": m["kind"], "owner_pid": pid,
                              "target_tid": m.get("target_tid") or "",
                              "deed_id": m.get("deed_id") or "",
                              "slander_id": m.get("slander_id") or "",
                              "officer_cid": m["officer_cid"],
                              "day": day, "result": m["result"], "tiding": line,
                              "secret": m.get("secret")})
    if pid_player and day % 7 == 3:
        _guard("the watch", _watch, conn, state, day, pid_player, out)
    mk = _month_key(day)
    if int(state.get("mission_month") or 0) < mk:
        first = not state.get("mission_month")
        state["mission_month"] = mk
        if not first:
            _guard("standing duties", _duties, conn, state, day, pid_player)
            _guard("AI missions", ai_month, conn, state, day, pid_player)
            _guard("AI sweeps", ai_investigate_month, conn, state, day,
                   pid_player)
            # CONVERSION: the proselytizing faiths' chaplains (their own helper,
            # their own cap and cursor - ai_month and AI_MONTH_CAP are untouched)
            # and the chaplain-seat check against each ruler's faith.
            _guard("AI conversion missions", _conversion_month, conn, state,
                   day, pid_player)
    # a ruler won by a preacher decides, in his own turn, whether his realm follows
    if state.get("conversion", {}).get("pending"):
        _guard("realm follows", _conversion_pending, conn, state, day)
    # the spymaster's staff (C6a): agents' tasks, informers' reports, catches - a failure logs
    # and never stops the day; spy_staff mutates `state` (this caller saves it)
    _guard("spy staff", _spy_daily, conn, state, day, pid_player, out)
    # the lord's bought go-betweens (cases C5g-2a) tell his tale on; mutates `state` likewise
    if state.get("go_betweens"):
        from db import go_between
        _guard("go-betweens", go_between.daily_step, conn, state, day)
    _trim(state)
    return out


# ---------------------------------------------------------------------------
# The watch at the lord's court: a foreign spy taken
# ---------------------------------------------------------------------------

def watch_p(conn, state, m, pid_player, day=None):
    """The weekly odds of taking this foreign spy at the lord's court: full
    strength only while the lord's spymaster is home and on duty (the dungeon's
    helper is the one source); his skill against the spy's."""
    from db import dungeon
    home = dungeon._spymaster_at_home(conn, pid_player, state=state, day=day)
    p = WATCH_P if home else WATCH_P * WATCH_UNWATCHED
    if home:
        mine = seat_holder(conn, pid_player, "spymaster")
        p += (_skill(conn, mine, "intrigue")
              - _skill(conn, m["officer_cid"], "intrigue")) / SKILL_DIV
    return max(WATCH_MIN, min(WATCH_MAX, p))


def _foreign_spy_line(conn, g, m, held):
    """Fixed narration: a foreign spy found out at the lord's court."""
    their = _title_name(g, _top_title_of(g, m["owner_pid"]) or "") or "a foreign court"
    _hp = _pron(conn, m.get("officer_cid"))["he"]       # bf1107 H-UI-1
    if m.get("kind") in CONVERSION_KINDS:
        if held:
            return (f"A preacher sent by {their} to turn your people from their "
                    f"faith has been taken within these walls; {_hp} waits in the "
                    "cells for your judgement.")
        return (f"A preacher sent by {their} to turn your people from their "
                "faith was found out within these walls, and got clear away.")
    if held:
        return (f"A spy in the pay of {their} has been taken within these "
                f"walls; {_hp} waits in the cells for your judgement.")
    return (f"A spy in the pay of {their} was found out within these walls, "
            "and got clear away.")


def _watch(conn, state, day, pid_player, out):
    g = None
    envoys = None
    for m in list(_missions(state)):
        if m.get("kind") not in ("spy_on_realm",) + CONVERSION_KINDS \
                or m.get("state") not in ACTIVE:
            continue
        # A resident envoy is a guest, clean and UNCATCHABLE (C6 W2): never
        # rolled against the watch, whatever errand he is also on.
        if envoys is None:
            from db import diplomacy as _dp
            envoys = _dp.envoy_cids(conn)
        if m.get("officer_cid") in envoys:
            continue
        if m.get("owner_pid") == pid_player:
            continue
        if g is None:
            g = _graph(conn)
        if g["holder"].get(m["target_tid"]) != pid_player:
            continue
        if not (int(m.get("arrive_day") or 0) <= day < int(m.get("due_day") or 0)):
            continue
        if m.get("kind") in CONVERSION_KINDS:
            # a preacher is no spy: the watch takes him only when his faith is
            # one the lord does not keep, and at its own (lower) strength
            from db import conversion_missions as cm
            wp = cm.watch_p(conn, m, pid_player)
        else:
            wp = watch_p(conn, state, m, pid_player, day)
        if h01(f"watch|{m['id']}|{day}") >= wp:
            continue
        m["state"], m["result"] = "caught", "taken at your court"
        ok = _guard("capture", _capture, conn, m, m["target_tid"], day)
        sender = m["owner_pid"]
        line = _foreign_spy_line(conn, g, m, bool(ok))
        _push_tiding(state, line)
        out["tidings"].append(line)
        out["events"].append({"kind": "foreign_spy_caught", "mission": m["id"],
                              "owner_pid": sender, "officer_cid": m["officer_cid"],
                              "day": day, "tiding": line})


# ---------------------------------------------------------------------------
# Standing duties (monthly, the lord's own council)
# ---------------------------------------------------------------------------

def _duties(conn, state, day, pid):
    if not pid:
        return
    from db import dungeon
    chan = seat_holder(conn, pid, "chancellor")
    if chan and on_duty(state, chan, day) and not dungeon.edge_of(conn, chan):
        tick = 2 if _skill(conn, chan, "diplomacy") >= 12 else 1
        tops = _held_titles(conn, pid)
        vass = set()
        for t in tops:
            for (cid,) in _rows(conn, "MATCH (v:TitleNode)-[:DE_FACTO_VASSAL_OF]->"
                                      "(l:TitleNode {id: $t}) "
                                      "MATCH (c:Character)-[:HOLDS_TITLE]->(v) "
                                      "WHERE NOT coalesce(c.is_dead, false) "
                                      "RETURN DISTINCT c.id", {"t": t}):
                if cid != pid:
                    vass.add(cid)
        for v in sorted(vass):
            if _rel(conn, v, pid, "opinion") < DUTY_OPINION_CAP:
                _fe()._bump_opinion(conn, v, pid, tick)
    chap = seat_holder(conn, pid, "chaplain")
    if chap and on_duty(state, chap, day) and not dungeon.edge_of(conn, chap):
        conn.execute("MATCH (c:Character {id: $c}) SET c.piety = "
                     "CASE WHEN coalesce(c.piety, 50) >= 100 THEN 100 "
                     "ELSE coalesce(c.piety, 50) + 1 END", {"c": pid})
    # A month of standing duty shows the lord each on-duty officer's seat skill
    # at work (bug 20261120-124102: newly hired strangers start untried).
    from db import skills as _skills_d
    for role in SEATS:
        holder = seat_holder(conn, pid, role)
        if holder and on_duty(state, holder, day) and not dungeon.edge_of(conn, holder):
            sk = _skills_d.SEAT_SKILL.get(role)
            if sk:
                _learn(conn, pid, holder, (sk,), "duty")


# ---------------------------------------------------------------------------
# The AI's missions (monthly, through the same door)
# ---------------------------------------------------------------------------

def _appetite(vals, kind):
    v = vals or {}
    if kind == "spy_on_realm":
        return max(0.0, 50 + v.get("ambition", 0) / 2 - v.get("honour", 0) / 2)
    if kind == "embassy":
        return max(0.0, 50 + v.get("sociability", 0) / 2 + v.get("compassion", 0) / 4)
    if kind == "fabricate_claim":
        return max(0.0, 20 + v.get("ambition", 0) / 2 + v.get("greed", 0) / 4)
    if kind == "forge_pretext":
        if v.get("honour", 0) > 10:
            return 0.0
        return max(0.0, 15 + v.get("ambition", 0) / 2 - v.get("honour", 0) / 2)
    if kind == "sanctify_cause":
        return max(0.0, v.get("zeal", 0) - 10.0)
    return 0.0


def _neighbours(g, ruler):
    """Rulers whose counties border this ruler's (their highest titles)."""
    mine = {t for t, h in g["holder"].items() if h == ruler and t in g["loc"]}
    locs = {g["loc"][t] for t in mine}
    near = set()
    for loc in locs:
        near |= g["adj"].get(loc, set())
    by_loc = {loc: t for t, loc in g["loc"].items()}
    out = set()
    for loc in near:
        t = by_loc.get(loc)
        h = g["holder"].get(t) if t else None
        if h and h != ruler:
            out.add(h)
    return sorted(out)


def ai_month(conn, state, day, pid_player):
    """The AI rulers' missions for the month: keyed order, keyed dice, by
    temperament and the seat's skill; at most AI_MONTH_CAP started
    world-wide, one per councillor (the start gates). Spies and embassies go
    to a neighbour (the player is a neighbour too); claims and causes keep
    their kinds' own gates."""
    from db import temperament
    mk = _month_key(day)
    started = 0
    g = _graph(conn)
    rulers = sorted({r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' "
              "AND NOT coalesce(c.is_dead, false) RETURN DISTINCT c.council_of")})
    held_rulers = set(g["holder"].values())
    rulers = [r for r in rulers if r and r != pid_player and r in held_rulers]
    rulers.sort(key=lambda r: h01(f"aimis|order|{r}|{mk}"))
    cache = {}
    for ruler in rulers:
        if started >= AI_MONTH_CAP:
            break
        vals = temperament.values_of(conn, ruler, cache)
        p = AI_RULER_P * (1.0 + vals.get("boldness", 0) / 200.0)
        if h01(f"aimis|{ruler}|{mk}") >= p:
            continue
        weights = []
        for kind in ("embassy", "fabricate_claim", "forge_pretext", "sanctify_cause"):
            off = seat_holder(conn, ruler, MISSION_KINDS[kind]["role"])
            if not off or active_of(state, off):
                continue
            w = _appetite(vals, kind) * (0.5 + _skill(
                conn, off, CONTEST[kind]["skill"]) / 20.0)
            if w > 0:
                weights.append((kind, off, w))
        if not weights:
            continue
        total = sum(w for _k, _o, w in weights)
        roll = h01(f"aimis|kind|{ruler}|{mk}") * total
        kind, off = weights[-1][0], weights[-1][1]
        for k, o, w in weights:
            if roll < w:
                kind, off = k, o
                break
            roll -= w
        top = _top_title_of(g, ruler)
        if MISSION_KINDS[kind]["reach"] == "realm":
            cands = _neighbours(g, ruler)
            if pid_player and pid_player in cands and kind == "spy_on_realm":
                cands = cands + [pid_player]        # the lord draws the eye
            cands = [c for c in cands if _top_title_of(g, c)]
            if not cands:
                continue
            pick = cands[int(h01(f"aimis|tgt|{ruler}|{mk}") * len(cands))]
            target = _top_title_of(g, pick)
        else:
            elig = eligible_targets(conn, ruler, kind, None, day, g=g, state=state)
            if not elig:
                continue
            target = elig[int(h01(f"aimis|tgt|{ruler}|{mk}") * len(elig))]["id"]
        r = start_mission(conn, ruler, top, kind, off, target, day,
                          state=state, ai=True, g=g)
        if r.get("ok"):
            started += 1
    # the AI spymasters' own staff (C6a): its own cap, so NOT counted in `started` (which is
    # the foreign missions this month - AI_MONTH_CAP and council_missions_probe G.1 read it)
    try:
        from db import spy_staff
        spy_staff.ai_month(conn, state, day, pid_player)
    except Exception as exc:
        print(f"[missions] spy staff ai month skipped: {exc}")
    return started


def _conversion_month(conn, state, day, pid_player):
    from db import conversion_missions as cm
    return cm.month_step(conn, state, day, pid_player)


def _conversion_pending(conn, state, day):
    from db import conversion_missions as cm
    return cm.step_pending(conn, state, day)


def ai_investigate_month(conn, state, day, pid_player):
    """Each month, the AI rulers whose spymaster is free may set him to sweep
    the court: always when a secret plot stands at their seat or aims at them,
    else on a keyed 15% chance. Its own cap and month cursor - AI_MONTH_CAP
    and ai_month's return value count foreign missions only."""
    mk = _month_key(day)
    if int(state.get("ai_inv_month") or 0) >= mk:
        return 0
    state["ai_inv_month"] = mk
    from db import dungeon, plots
    g = _graph(conn)
    held_rulers = set(g["holder"].values())
    rulers = sorted({r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' "
              "AND NOT coalesce(c.is_dead, false) RETURN DISTINCT c.council_of")})
    rulers = [r for r in rulers if r and r != pid_player and r in held_rulers]
    rulers.sort(key=lambda r: h01(f"aiinv|order|{r}|{mk}"))
    targets, courts = set(), set()
    if plots._has_plot_schema(conn):
        for t_id, c_id in _rows(
                conn, "MATCH (p:PlotNode) WHERE p.state IN ['brewing', 'ripe'] "
                      "AND coalesce(p.secrecy, 0) > 0 "
                      "RETURN coalesce(p.target_id, ''), coalesce(p.court_id, '') "
                      "ORDER BY p.id"):
            targets.add(t_id)
            courts.add(c_id)
    started = 0
    for ruler in rulers:
        if started >= AI_HOME_INVESTIGATE_CAP:
            break
        spy = seat_holder(conn, ruler, "spymaster")
        if not spy or not on_duty(state, spy, day) or dungeon.edge_of(conn, spy):
            continue
        top = _top_title_of(g, ruler)
        if not top:
            continue
        threatened = ruler in targets or (
            bool(courts) and _seat_fort(conn, ruler) in courts)
        if not threatened and h01(f"aiinv|{ruler}|{mk}") >= AI_HOME_INVESTIGATE_P:
            continue
        r = start_mission(conn, ruler, top, "investigate_court", spy, top, day,
                          state=state, ai=True, g=g)
        if r.get("ok"):
            started += 1
    return started


# ---------------------------------------------------------------------------
# The month step (Finances II contract: lines / gold_delta / stmts / flags)
# ---------------------------------------------------------------------------

def month_step(conn, state, title, ctx):
    """The month's cost of the matters still running on this title's account.
    A pure read: the charge rides gold_delta and the one 'Missions' line, with
    step 'missions' for the waterfall."""
    tid = title["id"]
    running = [m for m in _missions(state)
               if m.get("state") in ACTIVE and m.get("title_id") == tid
               and not m.get("ai")]
    cost = sum(int(m.get("cost_month") or 0) for m in running)
    # The resident envoys' stipends ride the same waterfall step (2.2).
    stipend, n_env = 0, 0
    payees = {}          # who the stipends reach (db/wages_pay.py): each envoy abroad, his own
    holder = title.get("holder_cid") or title.get("holder") or ""
    if holder:
        try:
            from db import diplomacy
            stipend, n_env = diplomacy.envoy_stipends(conn, holder)
            for e in diplomacy.envoys_of(conn, holder):
                if e.get("cid"):
                    payees[e["cid"]] = payees.get(e["cid"], 0) + int(diplomacy.ENVOY_STIPEND)
        except Exception as exc:
            print(f"[missions] envoy stipends unread: {exc}")
    # The player's covert staff (C6a): informers in rival halls and agents abroad. Their pay
    # rides "informer_payees" (never "payees"/"folk"), settled by finance's waterfall.
    spy_lines, spy_cost = [], 0
    if holder:
        try:
            from db import spy_staff
            spy_lines, spy_cost = spy_staff.month_lines(conn, state, holder, tid)
        except Exception as exc:
            print(f"[missions] spy stipends unread: {exc}")
            spy_lines, spy_cost = [], 0
    if cost <= 0 and stipend <= 0 and spy_cost <= 0:
        return {"lines": [], "gold_delta": 0, "stmts": [], "flags": {},
                "tidings": []}
    n = len(running)
    lines = []
    if cost > 0:
        # "folk": the running cost (couriers, horses, lodging, the bribes' go-betweens) reaches
        # the seat county's folk - finance_engine's waterfall credits a `folk` line's pay (was: burned).
        lines.append({"label": "Missions — %d %s afoot"
                               % (n, "matter" if n == 1 else "matters"),
                      "amount": -cost, "step": "missions", "folk": True})
    if stipend > 0:
        eline = {"label": "Envoys — %d abroad" % n_env,
                 "amount": -stipend, "step": "missions"}
        if payees and sum(payees.values()) == stipend:
            eline["payees"] = payees
        else:
            eline["folk"] = True      # no named envoy to pay: the seat county's folk, never a burn
        lines.append(eline)
    lines.extend(spy_lines)
    return {"lines": lines, "gold_delta": -(cost + stipend + spy_cost), "stmts": [],
            "flags": {"missions": n, "envoys": n_env, "spies": len(spy_lines)},
            "tidings": []}


# ---------------------------------------------------------------------------
# The book's view
# ---------------------------------------------------------------------------

def _phase(m, day):
    s = m.get("state")
    if s == "recalling":
        return "recalling"
    if s in ACTIVE:
        if not is_travel(m):
            return "at work"
        if day < int(m.get("arrive_day") or 0):
            return "on the road"
        return "at their court"
    if s == "caught":
        return "held"
    if is_travel(m) and int(m.get("home_day") or 0) > day:
        return "riding home"
    return "settled"


def view(state, pid, day_ord=None):
    """The ruler's missions for the Military book, newest last. `days_left`
    is due_day - day_ord (floored at 0) when the caller gives today's
    ordinal, else None."""
    out = []
    for m in _missions(state):
        if m.get("owner_pid") != pid:
            continue
        d = dict(m)
        d["label"] = MISSION_KINDS.get(m["kind"], {}).get("label", m["kind"])
        d["days_left"] = None if day_ord is None else \
            max(0, int(m["due_day"]) - int(day_ord))
        if day_ord is not None:
            d["phase"] = _phase(m, int(day_ord))
        out.append(d)
    return out


def _regard(conn, a, b):
    o, t = _rel(conn, a, b, "opinion"), _rel(conn, a, b, "trust")
    def word(v):
        return ("despises you" if v <= -60 else "dislikes you" if v <= -20 else
                "is cool toward you" if v < 10 else "thinks well of you" if v < 50
                else "is devoted to you")
    return {"opinion": o, "trust": t, "word": word(o)}


def council_book(conn, pid, day=None):
    with _book_reads():
        return _council_book(conn, pid, day)


def _council_book(conn, pid, day=None):
    """GET /api/council/book: each seat's holder, his skill (word + number:
    he is the lord's own sworn man), his regard of the lord, his current task
    (days left, the odds as a word), his standing duty, and the matters he
    could be sent on with why_not."""
    from db import skills, dungeon
    day = int(day if day is not None else _today(conn))
    state = _fe()._load_state(conn)
    g = _graph(conn)
    top = _top_title_of(g, pid)
    try:
        from db import war_engine as we
        _p, war_top, _k = we._player_war_title(conn)
        top = war_top or top
    except Exception:
        pass
    treasury = int(g["gold"].get(top) or 0)
    from db import council_engine as ce
    seats = []
    for role in SEATS:
        cid = seat_holder(conn, pid, role)
        sk = skills.SEAT_SKILL.get(role, "martial")
        # Hire and fire (2.5): the empty seat's grace, and whether he may be
        # moved now (an officer about a matter waits until he is home).
        entry = {"seat": role, "holder": None, "skill": None, "regard": None,
                 "task": None, "duty": DUTIES[role], "on_duty": False,
                 "away_status": "", "missions": [],
                 "grace_days": 0 if cid else ce.grace_days_left(state, pid, role, day),
                 "move_why": ce.abroad_why(state, cid, day) if cid else ""}
        if cid:
            v = _skill(conn, cid, sk)
            # gender rides so the panel says she/her of a woman in the seat
            # (bug inbox 11-03: "At home, he watches the court" of Edith Wright)
            _g = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gender, '')",
                      {"c": cid})
            entry["holder"] = {"cid": cid, "name": _name(conn, cid),
                               "gender": str((_g or [""])[0] or "")}
            if skills.knows_skill(conn, pid, cid, sk):
                entry["skill"] = {"name": sk, "value": v, "word": skills.skill_word(sk, v)}
            elif role == "captain":
                marshal_cid = seat_holder(conn, pid, "marshal") or ""
                w, slug = skills.marshal_judgement(conn, marshal_cid, cid, lord_cid=pid)
                entry["skill"] = {
                    "name": sk,
                    "value": None,
                    "word": w if (slug and w and w != "untried") else "untried",
                }
            else:
                entry["skill"] = {"name": sk, "value": None, "word": "untried"}
            entry["regard"] = _regard(conn, cid, pid)
            held = bool(dungeon.edge_of(conn, cid))
            m = active_of(state, cid)
            if m is None:
                m = next((x for x in reversed(_missions(state))
                          if x.get("officer_cid") == cid
                          and (_riding_home(x, day) or (x.get("state") == "caught"
                                                        and held))), None)
            if m is not None:
                task = {"mission_id": m["id"], "kind": m["kind"],
                        "label": (m["kind"] in ("look_into", "inquire")
                                  and _look_into_label(conn, pid, m.get("deed_id")))
                        or MISSION_KINDS[m["kind"]]["label"],
                        "target_tid": m["target_tid"],
                        "target_name": _title_name(g, m["target_tid"]),
                        "state": m["state"], "phase": _phase(m, day),
                        "days_left": max(0, int(m.get("due_day") or 0) - day)
                        if m.get("state") in ACTIVE else
                        max(0, int(m.get("home_day") or 0) - day),
                        "odds": None, "can_recall": m.get("state") == "running"}
                if m.get("state") == "running":
                    try:
                        task["odds"] = contest(conn, m, state, g)["word"]
                    except Exception:
                        task["odds"] = None
                entry["task"] = task
            entry["on_duty"] = on_duty(state, cid, day) and not held
            from db import council_inspections as _ci_bk
            entry["away_status"] = _guard("away status", _ci_bk.away_status_for, conn, pid, cid, state=state, day=day) or ""
            if held:
                entry["duty"] = "held at a foreign court"
            elif not entry["on_duty"] and not at_home_watching(state, cid, day):
                entry["duty"] = "away; the duty waits"
        for kind, spec in MISSION_KINDS.items():
            if spec["role"] != role or spec.get("reach") in ("deed", "soul", "case"):
                continue
            if kind == "spy_on_realm":
                continue        # the spymaster's staff (spy_staff) replaces the travelling spy
            why = ""
            targets = []
            if not cid:
                why = f"you have no {role}"
            elif entry["task"] is not None or not entry["on_duty"]:
                why = f"{_pron(conn, cid, entry['holder']['gender'])['he']} is already about another matter"
            elif treasury < spec["cost_month"]:
                why = "the treasury cannot bear a month of it"
            else:
                targets = eligible_targets(conn, pid, kind, None, day, g=g,
                                           state=state)
                if kind == "sanctify_cause":
                    faith = _lord_faith(conn, g, _held_titles(conn, pid), pid)
                    if _fervor(conn, faith) < spec["needs_fervor"]:
                        why = "the faithful are too cool for a cause"
                if kind in CONVERSION_KINDS:
                    from db import conversion_missions as cm
                    if cm.pulpitless(conn, pid):
                        why = "a faith without clergy sends no preacher"
                if not targets and not why:
                    why = f"no target lies within {_pron(conn, cid, entry['holder']['gender'])['his']} reach"
            chips = []
            for i, t in enumerate(targets[:BOOK_TARGETS]):
                odds = None
                if i < BOOK_ODDS:            # the nearest few carry their odds
                    try:
                        odds = contest(conn, {"kind": kind, "officer_cid": cid,
                                              "owner_pid": pid,
                                              "target_tid": t["id"]},
                                       state, g)["word"]
                    except Exception:
                        pass
                chip = {"id": t["id"], "name": t["name"], "odds": odds}
                for extra in ("faith", "faith_name", "ruler_name", "scope"):
                    if extra in t:          # the conversion kinds name the faith to be turned
                        chip[extra] = t[extra]
                chips.append(chip)
            entry["missions"].append({
                "kind": kind, "label": spec["label"], "available": not why,
                "why_not": why, "cost_month": spec["cost_month"],
                "travel": bool(spec.get("travel")), "targets": chips})
        seats.append(entry)
    _BK.m = None            # the seats are built; the envoys and spies pages read live (see _book_reads)
    from db import dungeon as _dg_tid
    return {"seats": seats, "day": day, "title_id": top,
            "envoys": _envoys_view(conn, pid, g, day),
            "spies": _spies_view(conn, pid, day, state, g),
            "tidings": list(state.get("tidings") or []),
            "dungeon_tidings": _dg_tid.recent_tidings(conn)}


def _spies_view(conn, pid, day, state, g):
    """The spymaster's staff page (spy_staff.book_view); a failure leaves the page empty."""
    try:
        from db import spy_staff
        return spy_staff.book_view(conn, pid, day, state=state, g=g)
    except Exception as exc:
        print(f"[missions] spies view skipped: {exc}")
        return {}


ENVOY_PICK_MAX = 10


def _envoy_named(conn, pid):
    """The souls the lord can put a name to (None = fail-open: all)."""
    try:
        from db import name_knowledge
        return name_knowledge.named_set(conn, pid)
    except Exception:
        return None


def _envoy_pickers(conn, e, named):
    """The souls an envoy's task may name, as the lord knows them: the courtiers
    at his court (befriend_courtier: diplomacy._validate_task wants one living at
    dest_fort, not the host) and those held by that realm (ransom_captive: held
    by to_top). Only souls the lord can name; at most ENVOY_PICK_MAX each."""
    out = {"courtiers": [], "captives": []}
    fort, host, top = e.get("dest_fort") or "", e.get("to_cid") or "", e.get("to_top") or ""
    try:
        if fort:
            from db.roster import fort_roster
            for r in sorted(fort_roster(conn, fort, deep=True), key=lambda r: (bool(r.get("is_placeholder")), r["id"])):
                if r["id"] in (host, e.get("cid")) or (named is not None and r["id"] not in named):
                    continue
                if "Player" in (r.get("roles") or []) or not r.get("name"):
                    continue
                out["courtiers"].append({"cid": r["id"], "name": r["name"]})
                if len(out["courtiers"]) >= ENVOY_PICK_MAX:
                    break
        if top:
            for cid, nm in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(t:TitleNode {id: $t}) "
                                       "WHERE NOT coalesce(c.is_dead, false) RETURN c.id, c.name "
                                       "ORDER BY c.id", {"t": top}):
                if named is not None and cid not in named:
                    continue
                out["captives"].append({"cid": cid, "name": nm or ""})
                if len(out["captives"]) >= ENVOY_PICK_MAX:
                    break
    except Exception as exc:
        print(f"[missions] envoy pickers skipped: {exc}")
    return out


def _envoys_view(conn, pid, g, day):
    """The book's envoys: those abroad (recall chip), the souls he could post,
    the courts that would receive one, and why not."""
    from db import diplomacy as dp
    st = dp.load_state(conn)
    span = dp.envoy_max_of(conn, pid)
    # menus-perf P1: the envoy facts (span, his envoys, the courts that take one, the hall's
    # candidate ids) are read ONCE for this request; offer_eligibility.one still judges every
    # candidate, it just no longer re-walks every realm court per candidate. Read-only inside.
    with dp.envoy_pass(conn, pid, st, g, span=span) as ctx:
        return _envoys_view_in(conn, pid, g, day, dp, st, span, ctx)


def _envoys_view_in(conn, pid, g, day, dp, st, span, ctx):
    menu = dp.envoy_tasks_menu(conn, pid, day)
    tasks_of = {x["envoy_id"]: x for x in menu["envoys"]}
    abroad = []
    envs = dp.envoys_of(conn, pid, st)
    named = _envoy_named(conn, pid) if envs else set()
    for e in envs:
        abroad.append({"envoy_id": e["id"], "cid": e["cid"],
                       "name": _name(conn, e["cid"]),
                       "court": _title_name(g, e.get("to_top") or ""),
                       "to_tid": e.get("to_top") or "", "state": e["state"],
                       "since": int(e.get("since") or 0),
                       "at_court": day >= int(e.get("arrive_day") or 0),
                       "can_recall": e["state"] == "posted",
                       "task": tasks_of.get(e["id"], {}),
                       **_envoy_pickers(conn, e, named)})
    open_courts = dp.open_envoy_courts(conn, st, pid, g, day)
    courts = [{"id": t["id"], "name": t["name"]} for t in open_courts[:BOOK_TARGETS]]
    if len(abroad) >= span or not open_courts:
        # envoy_post_for refuses every soul when his slots are full or no court takes one, so
        # offerable_envoys would walk the whole hall only to return []: say so without the walk
        cands = []
    else:
        hall = dp.envoy_candidates(conn, pid, st)
        ctx["cand_ids"] = {c["cid"] for c in hall}   # envoy_pool_ok reads this, not a rescan per soul
        cands = dp.offerable_envoys(conn, pid, hall, limit=12)
    why = ""
    if len(abroad) >= span:
        why = "that is all the envoys the chancellor can keep instructed"
    elif not courts:
        why = "no court would receive an envoy"     # the true reason first (no court: no soul is asked)
    elif not cands:
        why = "no soul of your household is free to go"
    return {"abroad": abroad, "max": span, "stipend": dp.ENVOY_STIPEND,
            "candidates": cands, "courts": courts, "available": not why,
            "why_not": why, "tasks": menu["tasks"], "gift_min_d": menu["gift_min_d"],
            "purses": menu["purses"], "suggestion": menu["suggestion"]}


# ---------------------------------------------------------------------------
# CASES C6b: the spymaster WATCHES a soul and READS HIS LETTERS (plan 10p, B2)
# ---------------------------------------------------------------------------
WATCH_LOG_CAP = 16              # (room, companions) entries a watch keeps
WATCH_WITH_TOP = 4              # companions a report names
WATCH_PLACES_TOP = 6
NOTICE_BASE_P, NOTICE_P_MIN, NOTICE_P_MAX = 0.15, 0.05, 0.5
_DAYS_WORD = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven"}
_HINT = {"conn": 0, "w": None, "l": None, "at": -999, "hour": -1}   # active watch / letters counts, apart


def _soul_active(conn, hour, kind="watch"):
    """The loaded state when a `kind` mission (watch | read_letters) MAY be running, else None. With none
    known no query is made: the hint is per connection, rechecked at most once a game day (a negative
    delta - a reload, a rewind - rechecks at once), and after a start / a finish."""
    key = "w" if kind == "watch" else "l"
    d = int(hour) - _HINT["at"]
    if _HINT["conn"] == id(conn) and _HINT[key] == 0 and 0 <= d < 24:
        return None
    st = _fe()._load_state(conn)
    act = [m.get("kind") for m in _missions(st) if m.get("kind") in SOUL_KINDS and m.get("state") in ACTIVE]
    _HINT.update(conn=id(conn), w=act.count("watch"), l=act.count("read_letters"), at=int(hour))
    return st if _HINT[key] > 0 else None


def _start_soul_mission(conn, pid, kind, watched, officer_cid, case_id, day_ord, state):
    def no(reason):
        return {"ok": False, "mission_id": "", "reason": reason, "line": reason}
    w, off = str(watched or "").strip(), str(officer_cid or "").strip() or seat_holder(conn, pid, "spymaster")
    if not pid or not w:
        return no("no one is named")
    if not off or not _officer_holds(conn, pid, kind, off):
        return no("you have no spymaster to set to it")
    if w in (pid, off):
        return no("that is not a soul your spymaster can watch")
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": w})
    if not row or row[0]:
        return no("that soul is not among the living")
    if case_id and not _one(conn, "MATCH (k:CaseNode {id: $k}) RETURN k.id", {"k": str(case_id)}):
        return no("no such case")
    P = _pron(conn, off)
    try:
        from db import dungeon
        if dungeon.edge_of(conn, off):
            return no(f"{P['he']} is held at another's pleasure")
    except Exception:
        pass
    own_save = state is None
    if own_save:
        state = _fe()._load_state(conn)
    day = int(day_ord if day_ord is not None else _today(conn))
    if any(x.get("state") in ACTIVE and x.get("kind") == kind and x.get("owner_pid") == pid
           for x in _missions(state)):
        return no("one of those is already afoot; let it run its course")
    if active_of(state, off):
        return no(f"{P['he']} is already about another matter")
    if not on_duty(state, off, day):
        return no(f"{P['he']} is still on the road home")
    mid = _new_id(state, day)
    due = day + int(MISSION_KINDS[kind]["days"])
    m = {"id": mid, "kind": kind, "officer_cid": off, "owner_pid": pid, "title_id": "", "target_tid": "",
         "deed_id": "", "case_id": str(case_id or ""), "watched": w, "started_day": day, "due_day": due,
         "cost_month": 0, "state": "running", "result": "", "ai": False, "log": [], "n": 0}
    _missions(state).append(m)
    _warm_worked(conn, m["case_id"])
    if kind == "watch":
        _guard("watch notice", _watch_notice, conn, m, day)     # BEFORE the save: m["noticed"] persists
    if own_save:
        _fe()._save_state(conn, state)
    _HINT["w"] = _HINT["l"] = None  # a mission now runs: the next tick reads the state
    return {"ok": True, "mission_id": mid, "reason": "", "id": mid, "due_day": due, "case_id": m["case_id"],
            "officer_cid": off, "watched": w,
            "line": "Your spymaster sets about it." if kind == "watch" else "Your spymaster sets about reading them."}


def start_watch(conn, pid, watched_cid, officer_cid="", case_id="", day_ord=None, state=None):
    """The spymaster (seat filled, free) follows `watched_cid` three days. One watch per lord at a time.
    -> {"ok", "mission_id", "reason", "due_day", "case_id", "officer_cid", "watched", "line"}."""
    return _start_soul_mission(conn, pid, "watch", watched_cid, officer_cid, case_id, day_ord, state)


def start_read_letters(conn, pid, watched_cid, officer_cid="", case_id="", day_ord=None, state=None):
    """The spymaster has `watched_cid`'s letters copied to the lord for five days; one at a time."""
    return _start_soul_mission(conn, pid, "read_letters", watched_cid, officer_cid, case_id, day_ord, state)


def notice_p(conn, officer, watched):
    """The chance the watched soul feels the eyes: 0.15, a Deceitful / Paranoid soul more alert, a
    clever spymaster less so (intrigue / 400), kept in 0.05..0.5."""
    tr = _traits_of(conn, watched)
    p = NOTICE_BASE_P + (0.10 if "deceitful" in tr else 0.0) + (0.10 if "paranoid" in tr else 0.0) \
        - _skill(conn, officer, "intrigue") / 400.0
    return max(NOTICE_P_MIN, min(NOTICE_P_MAX, p))


def _watch_notice(conn, m, day):
    """ONE roll keyed on (mission, watched), made at the start: noticed -> the watched soul keeps a
    memory that he was watched, and by whom (DYN_WATCH_NOTICED_MEMORY, the memory door)."""
    m["noticed"] = h01(f"watchnotice|{m['id']}|{m['watched']}") < notice_p(conn, m["officer_cid"], m["watched"])
    if not m["noticed"]:
        return
    import dialogue_dynamic_ext as ddx
    from db import memory_gen, drama_engine as de
    memory_gen.write_moment(conn, m["watched"], ddx.fill(ddx.DYN_WATCH_NOTICED_MEMORY,
                            officer=_name(conn, m["officer_cid"]) or "someone"), 6,
                            int(de.now_abs(conn)), about_id=m["officer_cid"])


def watch_tick(conn, now_min):
    """Once a game hour, from the idle pump: record (room, companions) for each ACTIVE watch - one query
    each. No watch afoot -> no query. Appends only when the room changes; the log keeps 16. Fail-soft."""
    hour = int(now_min) // 60
    if hour == _HINT["hour"]:
        return 0
    _HINT["hour"] = hour
    st = _soul_active(conn, hour, "watch")
    if st is None:
        return 0
    day, done = int(now_min) // 1440, 0
    for m in _missions(st):
        if m.get("kind") != "watch" or m.get("state") not in ACTIVE:
            continue
        rows = _rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(r:LocationNode) "
                           "OPTIONAL MATCH (o:Character)-[:LOCATED_IN]->(r) "
                           "WHERE o.id <> $c AND o.id <> $o AND o.id <> $l AND coalesce(o.is_dead, false) = false "
                           "RETURN r.id, r.name, collect(o.id)",
                     {"c": m["watched"], "o": m["officer_cid"], "l": m["owner_pid"]})
        if not rows or not rows[0][0]:
            continue
        rid, rname, with_ = rows[0][0], rows[0][1] or "", sorted(x for x in (rows[0][2] or []) if x)
        log = m.setdefault("log", [])
        hod = hour % 24
        if log and log[-1].get("r") == rid:      # same room: whoever came since is merged in (cap 12)
            had = list(log[-1].get("w") or ())
            now_w = sorted(set(had) | set(with_))[:12]
            changed = now_w != had
            if changed:
                log[-1]["w"] = now_w
            if (hod >= 22 or hod < 5) and not log[-1].get("nh"):
                log[-1]["nh"] = 1
                changed = True
            if changed:
                done += 1
            continue
        log.append({"d": day, "h": hod, "r": rid, "n": rname, "w": with_[:12]})
        del log[:-WATCH_LOG_CAP]
        done += 1
    if done:
        _fe()._save_state(conn, st)
    return done


def read_letters_hook(conn, letter, now):
    """Where a letter is born or delivered (post_engine): when its sender or recipient is under an active
    read_letters mission, the lord gets a readable copy and the mission counts it. A letter is copied
    once. -> True when copied. Never raises."""
    try:
        s, r = letter.get("sender_cid") or "", letter.get("recipient_cid") or ""
        if letter.get("read_by") or letter.get("origin") == "instrument" or not (letter.get("body") or "").strip():
            return False
        st = _soul_active(conn, int(now) // 60, "read_letters")
        if st is None:
            return False
        for m in _missions(st):
            if m.get("kind") != "read_letters" or m.get("state") not in ACTIVE:
                continue
            if m["watched"] not in (s, r) or m["owner_pid"] in (s, r):
                continue
            from db import post_engine as pe
            if not pe.copy_letter_for(conn, letter, m["owner_pid"], m["officer_cid"], int(now)):
                return False
            m["n"] = int(m.get("n") or 0) + 1
            letter["read_by"] = m["id"]
            if letter.get("id"):
                pe.save_letter(conn, letter)
            _fe()._save_state(conn, st)
            return True
    except Exception as exc:
        print(f"[missions] letters hook skipped: {exc}")
    return False


def _soul_gone(conn, m):
    """The officer dead, dismissed or held ends it ('cancelled', a tiding); the watched dying does not."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), "
                     "coalesce(c.council_of, '')", {"c": m["officer_cid"]})
    if not row or row[0] or row[1] != m["owner_pid"] or not _officer_holds(conn, m["owner_pid"], m["kind"],
                                                                         m["officer_cid"]):
        return True
    from db import dungeon
    return bool(dungeon.edge_of(conn, m["officer_cid"]))


def _step_soul_mission(conn, state, m, day):
    """daily_step for a watch / letters mission: None while it runs on, else the outcome word."""
    _HINT["w"] = _HINT["l"] = None
    if _soul_gone(conn, m):
        m["state"], m["result"] = "cancelled", "the officer is gone"
        return "cancelled"
    if day < int(m.get("due_day") or 0):
        return None
    return _resolve_watch(conn, state, m, day) if m["kind"] == "watch" else _resolve_letters(conn, state, m, day)


def _soul_word(conn, m, facts, day, named):
    from db import word
    lord, off = m["owner_pid"], m["officer_cid"]
    origin = word.seat_of(conn, lord) or _fort_of(conn, off) or ""
    return _guard("report", word.send_word, conn, facts=facts, subjects=[off] + sorted(named - {off}),
                  origin_id=origin, scope=word.HOUSEHOLD, kind="inquire", bearer=off,
                  at_minute=int(day) * 1440 + 600, deed_id=None, case_ids=[])


def _resolve_watch(conn, state, m, day):
    """Due: the places in order, the companions by count (top 4). A finding `watch` {c: companions,
    r: places, t: the watched} on the case when one is given, and the report by word (the lord's namer)."""
    import dialogue_dynamic_ext as ddx
    from collections import Counter
    from db import justice_engine as je, strongbox, word
    log, w, off = m.get("log") or [], m["watched"], m["officer_cid"]
    bed = strongbox.sleeping_room(conn, w)
    night_r, night_with, priv_cnt, places, night_names = "", "", Counter(), [], set()
    for e in log:
        nm, rid, eh = e.get("n") or "", e.get("r") or "", e.get("h")
        if (bool(e.get("nh")) or (eh is not None and (int(eh) >= 22 or int(eh) < 5))) and rid and rid != bed and nm:
            night_names.add(nm)
            if not night_r: night_r, night_with = nm, ((e.get("w") or [""])[0])
        if nm and nm not in places: places.append(nm)
        if len(e.get("w") or ()) == 1: priv_cnt[e["w"][0]] += 1
    places = places[:WATCH_PLACES_TOP]
    rec_places = [f"{p} (after dark)" if p in night_names else p for p in places]
    cnt = Counter(c for e in log for c in (e.get("w") or ()))
    top = [c for c, _n in sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[:WATCH_WITH_TOP]]
    m["state"], m["result"] = "done", "watched" if places else "saw nothing"
    if not places: return "nothing"
    if m.get("case_id"):
        _guard("findings", je.add_findings, conn, m["case_id"],
               [{"k": "watch", "c": top, "r": ", ".join(rec_places), "by": off, "d": day, "t": w}])
    days, t = f"these {_DAYS_WORD.get(int(m['due_day']) - int(m['started_day']), 'few')} days", word.tok
    facts = [ddx.fill(ddx.DYN_FIND_WATCH, watched=t(w), days=days, places=_and_list(places), **{"with": _and_list([t(c) for c in top])})
             if top else ddx.fill(ddx.DYN_FIND_WATCH_ALONE, watched=t(w), days=days, places=_and_list(places))]
    if night_r:
        facts.append(f"After dark, {t(w)} was seen astir in {night_r}" + (f" with {t(night_with)}." if night_with else " alone."))
    priv = next((c for c, n_ in sorted(priv_cnt.items(), key=lambda kv: (-kv[1], kv[0])) if n_ >= 2), "")
    if priv and len(facts) < 3:
        facts.append(f"{t(w)} met {t(priv)} privately apart from the hall more than once.")
    if m.get("case_id") and len(facts) < 3:
        from db import case_trail as _ct_w
        _sr = (_ct_w.trail_of(conn, (je.case_of(conn, m["case_id"]) or {}).get("deed_id") or "") or {}).get("room") or ""
        _hit = next((e.get("n") for e in log if _sr and e.get("r") == _sr and e.get("n")), "")
        if _hit and _hit != night_r:
            facts.append(f"{t(w)} was seen lingering about {_hit}.")
    m["word_id"] = _soul_word(conn, m, facts, day, {w, *top})
    return "done"


def _resolve_letters(conn, state, m, day):
    """Due: a finding `letters` {c: [watched], r: the count} and the report by word; zero still reports."""
    import dialogue_dynamic_ext as ddx
    from db import justice_engine as je, word
    n, w, off = int(m.get("n") or 0), m["watched"], m["officer_cid"]
    m["state"], m["result"] = "done", f"{n} read"
    if m.get("case_id"):
        _guard("findings", je.add_findings, conn, m["case_id"],
               [{"k": "letters", "c": [w], "r": str(n), "by": off, "d": day}])
    words = {0: "no", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven",
             8: "eight", 9: "nine", 10: "ten"}
    line = (ddx.fill(ddx.DYN_FIND_LETTERS_NONE, watched=word.tok(w)) if n == 0
            else ddx.fill(ddx.DYN_FIND_LETTERS_ONE, watched=word.tok(w)) if n == 1
            else ddx.fill(ddx.DYN_FIND_LETTERS, n=words.get(n, str(n)), watched=word.tok(w)))
    m["word_id"] = _soul_word(conn, m, [line], day, {w})
    return "done"
