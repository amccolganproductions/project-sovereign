"""
realm_facts — what a soul knows of the state of the REALM it lives in, as FACTS
lines for the dialogue prompt (macro economy M7, 2026-10-24). Facts, never
speech: the model voices them in the soul's own words.

The macro economy gives every NPC realm a story the dialogue must not
contradict: a lord in debt or in his creditors' hands, a harsh render, reeves
and bailiffs who steal, a riot, a steward sacked, a rising crushed or a lord
deposed. Without these lines a visited count, asked how his house fares, would
improvise against the simulation.

Prompt law (AGENTS.md): no example lines, no quoted phrasing. Each judgement is
drawn per subject and per week from a few plain wordings (econ_facts' habit),
so no phrase floods a county's mouths.

Who knows what:
- anyone living in a county (`folk_lines`): the render the lord takes (harsh or
  light), thieving reeves and bailiffs when the county's graft is high, a riot
  lately, a lord in debt or in his creditors' hands, a rising or a deposition
  in the last year, talk of another claim when the realm's pressure runs high;
- an NPC ruler himself (`court_lines`): his debt and its standing, the table he
  keeps, a steward he sacked or kept, a rising he faced;
- an NPC ruler's steward: the standing of the books (a thief's own skim is NOT
  here - his account is the book's, as with the player's steward);
- his marshal: men gone for want of pay, men unpaid in receivership;
- his chaplain or almoner: hunger and unrest in his lord's counties.
The player's own household is finance_facts' (unchanged). Every producer fails
open to [] - a missing fact is silence, never an error.
"""
import datetime
import json
import zlib

from db import econ_catalog as ec

YEAR_D = 365
GRAFT_HIGH, GRAFT_SOME = 60, 45
PRESSURE_TALK = 60
OFFICERS = {"steward": "steward", "seneschal": "steward", "chamberlain": "steward",
            "marshal": "marshal", "constable": "marshal",
            "chancellor": "chancellor", "spymaster": "spymaster",
            "chaplain": "chaplain", "almoner": "chaplain", "priest": "chaplain"}


def _h(key):
    return zlib.crc32(key.encode()) % 100_000


def _pick(options, key):
    return options[_h(key) % len(options)]


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _today(conn):
    r = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = r[0][0] if r and r[0][0] else datetime.date(1066, 1, 1)
    return d.date() if hasattr(d, "date") else d


def _name(conn, cid):
    if not cid:
        return ""
    r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (r[0][0] or "") if r else ""


_TIER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}


def _held(conn, cid):
    """[(title_id, tier)] a soul holds, ORDER BY id."""
    return [(r[0], r[1] or "Count") for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
              "RETURN t.id, t.tier ORDER BY t.id", {"c": cid})]


def _top_of(held):
    """finance_engine's rule: highest tier, then the greatest id."""
    if not held:
        return ""
    return max(held, key=lambda t: (_TIER.get(t[1], 0), t[0]))[0]


def _county_holder(conn, county_id):
    """(count title id, holder cid) of a county, or ('', '')."""
    r = _rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode)"
                    "-[:CAPITAL_LOCATION]->(c:LocationNode {id: $c}) "
                    "RETURN t.id, h.id ORDER BY t.id", {"c": county_id})
    return (r[0][0], r[0][1]) if r else ("", "")


def _is_player(conn, cid):
    r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    return bool(r) and "Player" in [str(x) for x in (r[0][0] or [])]


def _blob(conn, county_id):
    r = _rows(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": county_id})
    try:
        return json.loads(r[0][0] or "{}") if r else {}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Wordings (dealt per subject per week; plain, no distinctive vocabulary)
# ---------------------------------------------------------------------------

_LIGHT = ("the lord has eased the render this year",
          "the dues asked of the county are lighter than usual",
          "the reeves are asking less than the customary render")
_GRAFT_HIGH = ("the reeves and bailiffs are known to line their own purses",
               "much of what is paid in never reaches the lord, by common report",
               "the lord's officers here steal openly and nobody stops them")
_GRAFT_SOME = ("people suspect the reeves of keeping back part of the dues",
               "there are whispers that the bailiffs help themselves to the stores",
               "not everything collected here is thought to reach the lord")
_RIOT = ("the county rose against the reeves not long ago, and little is being paid",
         "there was a riot against the lord's officers lately; the dues are not coming in",
         "the folk turned on the reeves recently and the render is mostly unpaid")
_INDEBTED = ("the lord is said to be behind with his household's wages",
             "word is that the lord's people have gone short of their pay of late",
             "the lord is known to owe his own men their wages")
_BANKRUPT = ("the lord has not paid his household for many months, and some of his sworn men have left him",
             "the lord's people serve unpaid, and men are leaving him for want of pay",
             "the lord owes his own household more wages than his coffers can make good, and men are going")
_TALK = ("there is talk of who else might have a right to the lordship",
         "some say another claimant would do better by the county",
         "people speak quietly of a rival claim to the lord's seat")

# Scarcity v2.6: a great table the county ate at, or one held while it went hungry
_FEAST_OPEN = ("the lord opened his hall to the county for a great feast not long ago",
               "not long ago the lord feasted the whole county, and the folk still speak of it")
_FEAST_DEARTH = ("the lord feasted lavishly while the county went hungry, and it is remembered",
                 "the lord held a feast in the hungry season, and the folk have not forgotten it")
FEAST_TALK_D = 90                # a feast is common talk for a season

_DUES_SHORT = ("your dues come in short of what your lands should yield",
               "less reaches your coffers than your reeves collect, you suspect")
_TABLE = {"lean": ("you keep a lean hall to save coin",
                   "your household has been cut back and the table is plain"),
          "lordly": ("you keep a lordly hall and spend freely on it",
                     "your table and household are lavish, as befits your standing")}
_DEBT_SELF = {"indebted": ("you are behind with your household's wages",
                           "your coffers ran short and your people's wages stand owed"),
              "bankrupt": ("your household has gone unpaid for months, and some of your men have left you",
                           "you owe your own people more wages than your coffers can make good")}
_BOOKS = {"solvent": ("the lord's coffers are sound",
                      "the accounts balance and the lord owes no one"),
          "indebted": ("the household's wages stand in arrears",
                       "the accounts show back wages the lord has not yet paid"),
          "bankrupt": ("the household has gone unpaid for months, and men are leaving for want of pay",
                       "the books show wages owed for more than a season, and the lord's means cannot meet them")}


def _work_words(key):
    """'the mill' / 'a mine' for a finance_works key, for a facts line (no ids in prose)."""
    try:
        from db import finance_works as fw
        name = ((fw.WORKS.get(str(key or "")) or {}).get("name") or "").strip()
    except Exception:
        name = ""
    return f"the {name}" if name else "a new work"


def _recent(log, day, kinds, **match):
    """Entries of `log` in the last year of these kinds whose fields match."""
    out = []
    for e in log or []:
        if e.get("kind") not in kinds:
            continue
        if int(e.get("day") or 0) < day - YEAR_D:
            continue
        if all(e.get(k) == v for k, v in match.items()):
            out.append(e)
    return out


# ---------------------------------------------------------------------------
# The folk of a county
# ---------------------------------------------------------------------------

def folk_lines(conn, county_id, subject="", state=None, d=None):
    """<= 3 lines any resident of `county_id` knows of how the county is ruled."""
    try:
        if not county_id:
            return []
        from db import finance_engine as fe
        state = state if state is not None else fe._load_state(conn)
        d = d or _today(conn)
        day = d.toordinal()
        wk = day // 7
        key = f"{county_id}|{subject}|{wk}"
        tid, holder = _county_holder(conn, county_id)
        if not tid:
            return []
        if subject and subject == holder:
            # the lord himself: folk talk about "the lord" reads as about some
            # other man (live A/B 10-24: the count never voiced his own debt);
            # court_lines tell him in his own voice instead
            return []
        lines = []
        # the realm's money (the debt sits on the holder's top title)
        top = _top_of(_held(conn, holder)) if holder else ""
        status = ((state.get("npc_debt") or {}).get(top) or {}).get("status", "")
        if status == "bankrupt":
            lines.append(_pick(_BANKRUPT, "bk|" + key))
        elif status == "indebted":
            lines.append(_pick(_INDEBTED, "in|" + key))
        # a riot lately (the 90-day flight after one)
        if int((state.get("flight_until") or {}).get(county_id, 0) or 0) > day:
            lines.append(_pick(_RIOT, "ri|" + key))
        # the render the lord takes
        # (a harsh render is NOT repeated here: main._speaker_county_trouble
        # already tells every resident of the month's render - the A/B saw it
        # doubled; the lighter render is good news nothing else carries)
        rate = (state.get("tax") or {}).get(tid, "customary")
        if rate == "light":
            lines.append(_pick(_LIGHT, "tx|" + key))
        # the chain's graft
        corr = int(_blob(conn, county_id).get("corruption") or 0)
        if corr >= GRAFT_HIGH:
            lines.append(_pick(_GRAFT_HIGH, "gr|" + key))
        elif corr >= GRAFT_SOME:
            lines.append(_pick(_GRAFT_SOME, "gr|" + key))
        # a rising in the last year (the realm's top title), or talk of one
        rl = state.get("risings_log") or []
        # a rising's entry names the DEPOSED man's top title; after it the
        # county's holder (and top) changed, so match the county's own title too
        mine = {t for t in (top, tid) if t}
        rl = [e for e in rl if e.get("tid") in mine
              or mine & set(e.get("titles") or [])
              or e.get("new_top") in mine]
        done = False
        for e in reversed(_recent(rl, day, ("rising",))):
            lines.append(f"within the year {_name(conn, e.get('winner'))} took the "
                         f"lordship from {_name(conn, e.get('ruler'))} by a rising")
            done = True
            break
        if not done:
            for e in reversed(_recent(rl, day, ("crushed",))):
                lines.append(f"within the year a rising for {_name(conn, e.get('contender'))} "
                             f"was put down by the lord")
                done = True
                break
        if not done and top:
            v = float(((state.get("pressure") or {}).get(top) or {}).get("v", 0) or 0)
            if v >= PRESSURE_TALK:
                lines.append(_pick(_TALK, "pr|" + key))
        # the lord's table this season (scarcity v2.6): a feast in a hungry season is
        # remembered against him; a great or lavish one fed the county
        if holder:
            for e in reversed(state.get("npc_ai_log") or []):
                if (e.get("kind") != "sinks" or e.get("what") != "feast"
                        or e.get("ruler") != holder or int(e.get("day") or 0) < day - FEAST_TALK_D):
                    continue
                if e.get("dearth"):
                    lines.append(_pick(_FEAST_DEARTH, "fd|" + key))
                elif e.get("tier") in ("grand", "lavish"):
                    lines.append(_pick(_FEAST_OPEN, "fo|" + key))
                break
        return lines[:3]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# An NPC court: the ruler and his officers
# ---------------------------------------------------------------------------

def _ambition_court_line(conn, npc_cid, office, top, wk, war_state, viewer_cid):
    """War ambition P4: 1 compact private-counsel fact line (no numbers, no raw cb_*)."""
    try:
        from db import war_engine as we, war_warning as ww
        wst = war_state if war_state is not None else we._load_state(conn)
        amb = we.ambition_of(wst, top)
        if not amb:
            return ""
        tgt, stage = amb.get("target_top") or "", amb.get("stage") or ""
        sw = we.stage_words(stage, f"{npc_cid}|{wk}")
        cw = ww.cause_words(amb.get("cause") or "") or "an old grievance"
        signs = amb.get("signs") or {}
        if office in (None, "spymaster"):
            aim_viewer = bool(viewer_cid and tgt in {t for t, _ in _held(conn, viewer_cid)})
            who = "the lord before you" if aim_viewer else (ww._title_names(conn, [tgt]).get(tgt) or "a rival house")
            head = f"you mean war upon {who} over {cw}" if office is None else f"your lord means war upon {who} over {cw}"
            return f"{head}: {sw} (your own counsel, not common talk; do not blurt it)"
        if office == "marshal" and (stage in ("host", "ready") or (signs.get("drill") not in (None, "", "none")) or signs.get("companies")):
            return f"your lord is raising a host for a coming war: {sw} (private counsel; do not blurt it)"
        if office == "steward" and (stage == "chest" or int(amb.get("chest_goal_d") or 0) > 0):
            return "your lord is laying coin aside for a coming war and holding works back (private counsel; do not blurt it)"
        if office == "chancellor" and (stage == "friends" or amb.get("sought")):
            return "your lord has envoys seeking allies for a coming war (private counsel; do not blurt it)"
    except Exception:
        pass
    return ""


def court_lines(conn, npc_cid, state=None, d=None, war_state=None, viewer_cid=None):
    """<= 4 lines for an NPC ruler or an officer of an NPC ruler, or []."""
    try:
        r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, c.council_of",
                  {"c": npc_cid})
        if not r:
            return []
        roles = {str(x).strip().lower().replace(" ", "_") for x in (r[0][0] or [])}
        if "player" in roles:
            return []
        from db import finance_engine as fe
        state = state if state is not None else fe._load_state(conn)
        pr = state.get("player_rising") if isinstance(state, dict) else None
        rising_line = (f"you are pressing your claim to {pr.get('title_name') or 'their lands'} in an open rising; the lord's answer is still awaited"
                       if isinstance(pr, dict) and pr.get("claimant_id") == npc_cid else "")
        lord = r[0][1] or ""
        held = _held(conn, npc_cid)
        office = None
        if held:
            ruler = npc_cid
        elif lord:
            ruler = lord
            office = next((OFFICERS[o] for o in OFFICERS if o in roles), None)
            if not office:
                return [rising_line] if rising_line else []
        else:
            return [rising_line] if rising_line else []
        if _is_player(conn, ruler):
            return [rising_line] if rising_line else []
        d = d or _today(conn)
        day = d.toordinal()
        wk = day // 7
        key = f"{npc_cid}|{wk}"
        top = _top_of(held if ruler == npc_cid else _held(conn, ruler))
        if not top:
            return [rising_line] if rising_line else []
        rec = (state.get("npc_debt") or {}).get(top) or {}
        status = rec.get("status", "") or "solvent"
        lines = []
        amb_line = _ambition_court_line(conn, npc_cid, office, top, wk, war_state, viewer_cid)
        if amb_line:
            lines.append(amb_line)
        if rising_line:
            lines.append(rising_line)
        try:
            from db import npc_debt as _nd
            loan = _nd.project_loan_of(state, top)
        except Exception:
            loan = None
        if office is None:            # the ruler himself
            if status in _DEBT_SELF:
                lines.append(_pick(_DEBT_SELF[status], "ds|" + key))
            if loan:
                # scarcity v2.7: a loan he chose, for a work (not a debt he fell into)
                lines.append(f"you borrowed from {loan.get('lender_name') or 'a merchant'} to build "
                             f"{_work_words(loan.get('work'))}, and repay him month by month"
                             + (" - and you have missed a payment" if int(loan.get("missed") or 0) else ""))
            table = ((state.get("policy") or {}).get(top) or {}).get("table", "")
            if table in _TABLE:
                lines.append(_pick(_TABLE[table], "tb|" + key))
            ai = state.get("npc_ai_log") or []
            for e in reversed(_recent(ai, day, ("acute_review", "audit"), ruler=npc_cid)):
                out = e.get("outcome", "")
                if out == "dismissed":
                    lines.append(f"you dismissed your steward {_name(conn, e.get('steward'))} "
                                 "this year when an audit showed he had robbed you")
                    break
                if out == "replaced":
                    lines.append("you replaced your steward this year because your "
                                 "lands were failing under him")
                    break
            rl = state.get("risings_log") or []
            for e in reversed(_recent(rl, day, ("crushed",), ruler=npc_cid)):
                lines.append(f"this year you put down a rising in favour of "
                             f"{_name(conn, e.get('contender'))}")
                break
            v = float(((state.get("pressure") or {}).get(top) or {}).get("v", 0) or 0)
            if v >= PRESSURE_TALK:
                lines.append("your hold on your lands is shakier than it has been, "
                             "and you know there is talk against you")
            worst = 0
            for t_id, _tier in held:
                cr = _rows(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                                 "(c:LocationNode) RETURN c.id ORDER BY c.id", {"t": t_id})
                if cr:
                    worst = max(worst, int(_blob(conn, cr[0][0]).get("corruption") or 0))
            if worst >= GRAFT_HIGH:
                lines.append(_pick(_DUES_SHORT, "gs|" + key))
        elif office == "steward":
            lines.append("the books: " + _pick(_BOOKS.get(status, _BOOKS["solvent"]), "bo|" + key))
            if loan:
                lines.append(f"the books carry a loan from {loan.get('lender_name') or 'a merchant'} "
                             f"for {_work_words(loan.get('work'))}, repaid month by month")
            if int(rec.get("months_short") or 0) >= 2:
                lines.append("the lord's spending has outrun his income for months")
        elif office == "marshal":
            gone = int(rec.get("deserted") or 0)
            if gone:
                lines.append(f"{gone} of the lord's sworn men have left for want of pay")
            if status == "bankrupt":
                lines.append("the men are not being paid in full while the creditors take the render")
        elif office == "chaplain":
            from db import econ as _econ
            est = _econ.load(conn)
            hungry, restless = 0, 0
            for tid, _tier in _held(conn, ruler):
                cr = _rows(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                                 "(c:LocationNode) RETURN c.id ORDER BY c.id", {"t": tid})
                if not cr:
                    continue
                if _econ.band_of(est, cr[0][0]) in (ec.BAND_DEARTH, ec.BAND_FAMINE):
                    hungry += 1
                if int((state.get("unrest") or {}).get(tid, 0) or 0) >= 50:
                    restless += 1
            if hungry:
                lines.append("people are going hungry in the lord's lands and the poor "
                             "come to the holy house for bread")
            if restless:
                lines.append("there is anger against the lord among his people")
        return lines[:4]
    except Exception:
        return []
