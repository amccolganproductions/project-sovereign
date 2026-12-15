"""
war_ambition_probe - rulers who prepare before they strike (war-ambition P1;
plans/war-ambition.md, Revisions 1-2): the ambition store, its birth, its
monthly stage, its declaration and its death.

A  the pure rules: the birth term, patience by temper, the campaigning season,
   the gaps and the stage they name, the chest the war needs, the stage words
B  birth (stub context): an ambitious but weak ruler forms an ambition instead
   of declaring; a short chest forms one; a strong ruler with a full chest still
   declares; no war state, no ambition; the player never holds one; one a realm
C  the monthly re-judge: the stage moves as the gaps close; he declares at
   "ready" (the bold in any month, the cautious wait for the season); the
   promised allies count at most AI_CALL_MAX a side
D  death: the cause lapses, patience runs out, a marriage binds the houses,
   arrears, one liege, a target without land, a truce, the ruler dies (the heir
   takes it up - a deed - or lets it lie)
E  determinism: the same days give the same store; the store survives a JSON
   round trip between every day (the daily pass saves and reloads the state)
F  the chest goal reaches ruler_ai (reserve_of's chest term) and the hooks read
G  on a world copy: a real marriage and a real vassalage end a real ambition;
   the store round-trips through the war state column

STUB context for B-E (no world, no LLM, no probes run inside): the slice of
WarContext the declaration judgement and the monthly step read, with the
judged ratio under the probe's hand. Short, no soak.
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import war_engine as we  # noqa: E402
from db import finance_engine  # noqa: E402
from db import ruler_ai  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


EVEN = {}
BOLD = {"boldness": 80, "ambition": 80}
CAUTIOUS = {"boldness": -80, "rationality": 80}
APRIL = datetime.date(1067, 4, 10).toordinal()        # in the campaigning season
JANUARY = datetime.date(1067, 1, 10).toordinal()      # out of it


# ---------------------------------------------------------------- stub context

class Ctx:
    """The slice of WarContext the declaration judgement and the monthly step read."""

    def __init__(self, strengths=None, gold=None, rulers=None, liege=None):
        s = strengths or {"A": 1000, "D": 1000}
        self._title = {t: ("King", 0, m, "", t) for t, m in s.items()}
        self._liege = dict(liege or {})
        self._ruler = dict(rulers or {t: "r_" + t for t in s})
        self._gold = dict(gold or {t: 10 ** 9 for t in s})
        self._counties = {t: [(t + "_c", t + "_loc")] for t in s}
        self._truce = False
        self.day_ord = 0
        self._player_war = (None, None)

    def realm_top(self, tid):
        cur = tid
        while cur in self._liege:
            cur = self._liege[cur]
        return cur

    def members(self, top):
        return sorted(t for t in self._title if t == top or self._liege.get(t) == top)

    def strength(self, top):
        return sum(self._title[t][2] for t in self.members(top))

    def ruler_of(self, top):
        return self._ruler.get(top)

    def gold(self, top):
        return self._gold.get(top, 0)

    def counties(self, top):
        return self._counties.get(top, [])

    def truce_between(self, a, b):
        return self._truce

    def faith_of(self, top):
        return None

    def opinion(self, a, b):
        return 0

    def esteem(self, a, b):
        return 0

    def fear(self, a, b):
        return 0

    def title_name(self, t):
        return t


# the reads the stub cannot answer, patched for B-F (section G puts the real ones back)
REAL = {k: getattr(we, k) for k in (
    "_county_adders", "martial_of", "_religion_facts", "_rivals_of", "_evaluators", "_vals_of",
    "_appetite_of", "_player_war_top", "_judged_ratio", "_declare_war", "h01", "active_wars",
    "_ambition_taken_up_deed")}
REAL["war_catalog.get"] = we.war_catalog.get
REAL["war_catalog.all_ids"] = we.war_catalog.all_ids
REAL["fe._load_state"] = finance_engine._load_state
we._county_adders = lambda conn, top: {}
we.martial_of = lambda conn, cid: 10
we.active_wars = lambda conn: []
finance_engine._load_state = lambda conn: {}
we._religion_facts = lambda conn, day: {}
we._rivals_of = lambda conn, ctx: {}
we._evaluators = lambda conn: ["A", "D"]
VALS = {"v": EVEN}
we._vals_of = lambda conn, ctx, cid: VALS["v"]
MIN_RATIO = {"v": 0.8}
we._appetite_of = lambda conn, ctx, ruler: (MIN_RATIO["v"], 1.0)
PLAYER = {"v": (None, None)}
we._player_war_top = lambda conn, ctx: PLAYER["v"]
RATIO = {"v": 0.6}


def _stub_ratio(conn, ctx, a, d, allies_a=(), allies_d=()):
    return RATIO["v"]


we._judged_ratio = _stub_ratio
DECLARED = []


def _fake_declare(conn, ctx, cb_id, a, d, opening, day, ev, **k):
    DECLARED.append((a, d, cb_id, day))
    return f"war_{cb_id}_{a}_{d}_{day}"


we._declare_war = _fake_declare
OPEN = {"v": [{"goal_title": "g"}]}
we.war_catalog.get = lambda cid: dict(REAL["war_catalog.get"](cid), valid=lambda c, x, a, d: list(OPEN["v"]))
we.war_catalog.all_ids = lambda: ["cb_de_jure"]
ROLL = {"v": None}
we.h01 = lambda key: REAL["h01"](key) if ROLL["v"] is None else ROLL["v"]
TAKEN_UP = []
we._ambition_taken_up_deed = lambda conn, ctx, top, target, amb, heir, day_ord=None: TAKEN_UP.append((top, heir))


def weekly(ctx, state, day, top="A", wars=None):
    we._evaluate_realm(None, ctx, top, day, [], wars=wars or [], state=state)


def month_step(ctx, state, day, wars=None):
    ctx.day_ord = day
    we._ambition_pass(None, state, day, [], ctx)


def reset():
    DECLARED.clear()
    TAKEN_UP.clear()
    OPEN["v"] = [{"goal_title": "g"}]
    ROLL["v"] = None
    RATIO["v"] = 0.6
    MIN_RATIO["v"] = 0.8
    VALS["v"] = EVEN
    PLAYER["v"] = (None, None)


def born(ctx=None, ratio=0.6, vals=EVEN, day=APRIL):
    """A state holding one ambition of A against D, formed through the real weekly door."""
    reset()
    ctx = ctx or Ctx()
    RATIO["v"] = ratio
    VALS["v"] = vals
    ROLL["v"] = 0.0
    st = {}
    weekly(ctx, st, day)
    ROLL["v"] = None
    return ctx, st


def next_month_day(day, k=1):
    d = datetime.date.fromordinal(day)
    m = d.month - 1 + k
    return datetime.date(d.year + m // 12, m % 12 + 1, 28).toordinal()


# ------------------------------------------------------------------------- A

def section_pure():
    print("A  the pure rules")
    # the birth term
    check("ambition_f is zero below the floor of reach", we.ambition_f(0.39, 0.8) == 0.0)
    check("ambition_f is zero at and above the bar", we.ambition_f(0.8, 0.8) == 0.0
          and we.ambition_f(1.5, 0.8) == 0.0)
    f1, f2 = we.ambition_f(0.5, 0.8), we.ambition_f(0.7, 0.8)
    check("ambition_f rises from the floor to the bar, never past AMBITION_F_MAX",
          0.0 < f1 < f2 < we.AMBITION_F_MAX + 1e-9, f"{f1} {f2}")
    # patience by temper
    pb, pc, pe = (we.ambition_patience(BOLD), we.ambition_patience(CAUTIOUS),
                  we.ambition_patience(EVEN))
    check("patience: the bold give up first, the rational and cautious last",
          pb < pe < pc, f"{pb} {pe} {pc}")
    check("patience stays inside 6..24 months",
          all(6 <= we.ambition_patience(v) <= 24 for v in (
              {"rationality": 100, "boldness": -100}, {"rationality": -100, "boldness": 100},
              BOLD, CAUTIOUS, EVEN)))
    # the campaigning season
    check("a cautious ruler waits for the season: no declaring in January",
          we.ready_p(CAUTIOUS, 1) == 0.0 and we.ready_p(CAUTIOUS, 5) > 0.0)
    check("a bold ruler rides sooner than a cautious one, in or out of season",
          we.ready_p(BOLD, 1) > we.ready_p(CAUTIOUS, 1)
          and we.ready_p(BOLD, 5) > we.ready_p(CAUTIOUS, 5))
    check("ready_p is a probability", all(0.0 <= we.ready_p(v, m) <= 1.0
                                          for v in (BOLD, CAUTIOUS, EVEN) for m in range(1, 13)))
    check("an ambitious heir takes it up more often than a gentle one",
          we.heir_takes_p({"ambition": 90, "boldness": 50})
          > we.heir_takes_p({"ambition": -90, "compassion": 80}))
    # the chest the war needs
    need = we.war_chest_need(1000)
    check("the chest goal is the declaration gate when the ratio is at the bar",
          we.ambition_chest_goal(1000, 0.8, 0.8) == need == ruler_ai.war_chest_of(1000))
    check("a short ratio asks a bigger host, so a bigger chest",
          we.ambition_chest_goal(1000, 0.6, 0.8) > need
          and we.ambition_chest_goal(1000, 0.4, 0.8) > we.ambition_chest_goal(1000, 0.6, 0.8))
    check("the goal at the floor of reach is double (no divide by nothing below it)",
          we.ambition_chest_goal(1000, 0.0, 0.8) == we.ambition_chest_goal(1000, 0.4, 0.8)
          <= 2 * need + 2)
    # the gaps and the stage
    g = we.ambition_gaps(0, need, 0.8, 0.8, EVEN)
    check("chest empty, strength at the bar: the chest is the gap", we.ambition_stage(g) == "chest", str(g))
    g = we.ambition_gaps(need, need, 0.4, 0.8, EVEN)
    check("chest full, strength at the floor: a strength stage", we.ambition_stage(g) in ("host", "friends"), str(g))
    g = we.ambition_gaps(need, need, 0.8, 0.8, EVEN)
    check("nothing open: ready", we.ambition_stage(g) == "ready", str(g))
    gb = we.ambition_gaps(need, need, 0.5, 0.8, BOLD)
    gc = we.ambition_gaps(need, need, 0.5, 0.8, CAUTIOUS)
    check("the bold raise their own banners, the rational seek friends",
          we.ambition_stage(gb) == "host" and we.ambition_stage(gc) == "friends",
          f"{gb} {gc}")
    seq = [we.ambition_stage(we.ambition_gaps(h, need, r, 0.8, EVEN))
           for h, r in ((0, 0.5), (need, 0.5), (need, 0.65), (need, 0.8))]
    check("the stage walks as the gaps close: chest, then strength, then ready",
          seq[0] == "chest" and seq[1] in ("host", "friends") and seq[3] == "ready", str(seq))
    # the words
    words = {we.stage_words(s, f"k{i}") for s in we.AMBITION_STAGES for i in range(9)}
    check("stage words: 3 variants each, no digit anywhere",
          all(len({we.stage_words(s, f"k{i}") for i in range(30)}) == 3 for s in we.AMBITION_STAGES)
          and not any(ch.isdigit() for w in words for ch in w))
    check("stage words are deterministic and an unknown stage is empty",
          we.stage_words("chest", "x") == we.stage_words("chest", "x") and we.stage_words("nope", "x") == "")
    # allies
    ctx = Ctx({"A": 1000, "D": 1000, "X": 1000, "Y": 1000, "Z": 1000})
    own = we._judged_banners(ctx, "A", "D")
    two = we._judged_banners(ctx, "A", "D", ["X", "Y"])
    three = we._judged_banners(ctx, "A", "D", ["X", "Y", "Z"])
    w = we.COMMIT_ALLY / we.HOST_COMMIT_FRAC
    check("no allies: the banners as ever", own == (1000, 1000))
    check("a promised ally adds COMMIT_ALLY/HOST_COMMIT_FRAC of his realm",
          abs(two[0] - (1000 + 2 * 1000 * w)) < 1e-6 and two[1] == 1000, str(two))
    check("at most AI_CALL_MAX allies count on a side", three == two, f"{three} vs {two}")
    both = we._judged_banners(ctx, "A", "D", ["X"], ["Y"])
    check("the defender's friends count too", both[1] > 1000 and both[0] > 1000)
    # Argon (war-ambition P2 review 10-26): the cap keeps the STRONGEST allies, as ai_calls calls
    # them, not the first two by title id
    ctx = Ctx({"A": 1000, "D": 1000, "X": 100, "Y": 200, "Z": 5000})
    big = we._judged_banners(ctx, "A", "D", ["X", "Y", "Z"])
    check("the cap on promised allies keeps the strongest two, not the first two by id",
          abs(big[0] - (1000 + (5000 + 200) * w)) < 1e-6, str(big))


# ------------------------------------------------------------------------- B

def section_birth():
    print("B  birth")
    # weak but ambitious: below his bar, within reach
    reset()
    ctx, st = born(ratio=0.6)
    a = we.ambition_of(st, "A")
    check("a weak ruler forms an ambition instead of declaring",
          a is not None and DECLARED == [], f"{a} {DECLARED}")
    check("the record names target, cause, stage, goal and why",
          a and a["target_top"] == "D" and a["cause"] == "cb_de_jure" and a["why"] == ["host"]
          and a["stage"] in we.AMBITION_STAGES and a["chest_goal_d"] >= we.war_chest_need(1000)
          and a["since"] == APRIL and a["ruler"] == "r_A", str(a))
    check("the birth is logged", [e["kind"] for e in st.get("ambition_log", [])] == ["born"]
          and st["ambition_log"][0]["top"] == "A")
    # a short chest with a strong hand
    reset()
    ctx = Ctx(gold={"A": 5, "D": 10 ** 9})
    ctx, st = born(ctx=ctx, ratio=1.4)
    a = we.ambition_of(st, "A")
    check("a short chest turns a passing roll into an ambition (stage: the chest)",
          a is not None and a["why"] == ["chest"] and a["stage"] == "chest" and DECLARED == [], str(a))
    # the same ruler with a full chest and the strength declares
    reset()
    ctx = Ctx()
    RATIO["v"] = 1.4
    ROLL["v"] = 0.0
    st = {}
    weekly(ctx, st, APRIL)
    check("a strong ruler with a full chest still declares, and holds no ambition",
          DECLARED == [("A", "D", "cb_de_jure", APRIL)] and not st.get("ambitions"), str(DECLARED))
    # no war state: the week is as it always was
    reset()
    ctx = Ctx(gold={"A": 5, "D": 10 ** 9})
    RATIO["v"] = 1.4
    ROLL["v"] = 0.0
    weekly(ctx, None, APRIL)
    ctx = Ctx()
    RATIO["v"] = 0.6
    weekly(ctx, None, APRIL)
    check("without the war state a short chest or a weak hand declares nothing and records nothing",
          DECLARED == [])
    # below the floor of reach
    reset()
    ctx, st = born(ratio=0.3)
    check("below half his bar the war is out of reach: no ambition", not st.get("ambitions"))
    # the roll is the same one that would declare: no pass, no ambition
    reset()
    RATIO["v"] = 0.6
    ROLL["v"] = 0.999
    st = {}
    weekly(Ctx(), st, APRIL)
    check("a failed roll forms nothing", not st.get("ambitions") and DECLARED == [])
    # the cause must be valid after the roll
    reset()
    OPEN["v"] = []
    RATIO["v"] = 0.6
    ROLL["v"] = 0.0
    st = {}
    weekly(Ctx(), st, APRIL)
    check("no valid cause, no ambition", not st.get("ambitions"))
    # Argon (war-ambition P2 review 10-26): no ambition upon a house bound by marriage or upon an
    # ally - _ambition_month would end it at once, and birth and abandon would loop every month
    import db.alliances as al_b
    real_bond_b, real_allied_b = al_b.bond_between, al_b.allied
    for what, patch in (("a marriage binds the houses",
                         lambda: setattr(al_b, "bond_between", lambda conn, a, b: {"a": "x", "b": "y", "kind": "married"})),
                        ("the realms are allied",
                         lambda: (setattr(al_b, "bond_between", lambda conn, a, b: None),
                                  setattr(al_b, "allied", lambda conn, a, b, ctx=None, wst=None: True)))):
        reset()
        patch()
        try:
            ctx_k, st_k = born(ratio=0.6)
        finally:
            al_b.bond_between, al_b.allied = real_bond_b, real_allied_b
        check(f"no ambition is born when {what}", not st_k.get("ambitions") and DECLARED == [],
              f"{st_k} {DECLARED}")
    # the player never holds one
    reset()
    PLAYER["v"] = ("r_A", "A")
    RATIO["v"] = 0.6
    ROLL["v"] = 0.0
    st = {}
    weekly(Ctx(), st, APRIL)
    check("the player's own banner never forms an ambition", not st.get("ambitions"))
    # one a realm: a ruler with an ambition forms no second and does not roll for its target
    reset()
    ctx3 = Ctx({"A": 1000, "D": 1000, "E": 1000})
    we._evaluators = lambda conn: ["A", "D", "E"]
    ctx3, st = born(ctx=ctx3, ratio=0.6)
    first = we.ambition_of(st, "A")
    ROLL["v"] = 0.0
    weekly(ctx3, st, APRIL + 7)
    ROLL["v"] = None
    check("one ambition a realm, however the dice fall",
          len(st["ambitions"]) == 1 and we.ambition_of(st, "A")["target_top"] == first["target_top"]
          and [e["kind"] for e in st["ambition_log"]].count("born") == 1)
    we._evaluators = lambda conn: ["A", "D"]
    # a ruler already nursing a war strikes elsewhere on a good chance: the ambition ends
    reset()
    ctx3 = Ctx({"A": 1000, "D": 1000, "E": 1000})
    we._evaluators = lambda conn: ["A", "D", "E"]
    ctx3, st = born(ctx=ctx3, ratio=0.6)
    tgt = st["ambitions"]["A"]["target_top"]
    other = "E" if tgt == "D" else "D"
    RATIO["v"] = 1.5
    ROLL["v"] = 0.0
    weekly(ctx3, st, APRIL + 7)
    ROLL["v"] = None
    check("striking at another realm spends the ambition (logged as declared)",
          DECLARED and DECLARED[0][1] == other and not st["ambitions"]
          and st["ambition_log"][-1]["kind"] == "declared", f"{DECLARED} {st.get('ambition_log')}")
    we._evaluators = lambda conn: ["A", "D"]


# ------------------------------------------------------------------------- C

def section_month():
    print("C  the monthly re-judge")
    # the stage moves as the gaps close
    reset()
    ctx = Ctx(gold={"A": 100, "D": 10 ** 9})
    ctx, st = born(ctx=ctx, ratio=0.55)
    check("born with the chest and the strength both short", st["ambitions"]["A"]["why"] == ["host", "chest"], str(st["ambitions"]["A"]))
    day = next_month_day(APRIL, 1)
    RATIO["v"] = 0.55
    month_step(ctx, st, day)
    s1 = st["ambitions"]["A"]["stage"]
    check("a month on, the chest is still the biggest gap", s1 == "chest", s1)
    ctx._gold["A"] = 10 ** 9      # the chest fills
    day = next_month_day(APRIL, 2)
    month_step(ctx, st, day)
    s2 = st["ambitions"]["A"]["stage"]
    check("the chest filled: the strength is the gap now (host or friends)", s2 in ("host", "friends"), s2)
    RATIO["v"] = 0.8
    day = next_month_day(APRIL, 3)
    ROLL["v"] = 0.9999            # he is ready, but the dice say wait this month
    month_step(ctx, st, day)
    check("the strength closed: ready", st["ambitions"]["A"]["stage"] == "ready"
          and DECLARED == [])
    check("every stage change is logged",
          [e["to"] for e in st["ambition_log"] if e["kind"] == "stage"] == [s2, "ready"]
          or [e["to"] for e in st["ambition_log"] if e["kind"] == "stage"] == ["host", "ready"],
          str([e for e in st["ambition_log"] if e["kind"] == "stage"]))
    # he declares at ready
    ROLL["v"] = 0.0
    day = next_month_day(APRIL, 4)
    month_step(ctx, st, day)
    check("he declares at ready through the normal door; the ambition is spent",
          DECLARED and DECLARED[-1][:3] == ("A", "D", "cb_de_jure") and not st["ambitions"]
          and st["ambition_log"][-1]["kind"] == "declared" and st["ambition_log"][-1]["why"] == "ready",
          f"{DECLARED} {st['ambition_log'][-1]}")
    # the cautious wait for the season; the bold do not
    for vals, month_day, label, expect in (
            (CAUTIOUS, JANUARY, "a cautious ruler waits out the winter", False),
            (CAUTIOUS, APRIL, "a cautious ruler rides in the season", True),
            (BOLD, JANUARY, "a bold ruler does not wait for the season", True)):
        reset()
        ctx, st = born(ratio=0.8 - 0.01, vals=vals, day=month_day)
        # born just under the bar; the strength reaches it a month on
        RATIO["v"] = 0.8
        VALS["v"] = vals
        ROLL["v"] = 0.01
        d = datetime.date.fromordinal(month_day)
        later = datetime.date(d.year + (d.month // 12), d.month % 12 + 1, 28).toordinal()
        month_step(ctx, st, later)
        check(label, bool(DECLARED) == expect, f"{DECLARED} p={we.ready_p(vals, datetime.date.fromordinal(later).month)}")
    # a busy host or a busy target waits
    reset()
    ctx, st = born(ratio=0.6)
    RATIO["v"] = 0.8
    ROLL["v"] = 0.0
    wars = [{"id": "w", "attacker_title": "D", "defender_title": "Q", "detail": "{}"}]
    ctx.day_ord = next_month_day(APRIL, 1)
    we._ambition_month(None, ctx, st, "A", st["ambitions"]["A"], ctx.day_ord,
                       datetime.date.fromordinal(ctx.day_ord).year * 12 + datetime.date.fromordinal(ctx.day_ord).month,
                       [], wars)
    check("the target already at war: he waits (no declaration, the ambition stands)",
          not DECLARED and "A" in st["ambitions"])
    # the chest gate holds at the door
    reset()
    ctx, st = born(ratio=0.6)
    RATIO["v"] = 0.8
    ROLL["v"] = 0.0
    ctx._gold["A"] = 3
    month_step(ctx, st, next_month_day(APRIL, 1))
    check("a chest that has run short again is not ready: no declaration",
          not DECLARED and st["ambitions"]["A"]["stage"] == "chest", str(st["ambitions"]["A"]))
    # a judged month is not judged twice
    reset()
    ctx, st = born(ratio=0.6)
    day = next_month_day(APRIL, 1)
    month_step(ctx, st, day)
    log_n = len(st["ambition_log"])
    jm = st["ambitions"]["A"]["judged_m"]
    RATIO["v"] = 0.45
    month_step(ctx, st, day + 1)
    check("one judgement a month: the second pass in the month changes nothing",
          st["ambitions"]["A"]["judged_m"] == jm and len(st["ambition_log"]) == log_n)
    # the monthly judgement waits for the realm's own day
    reset()
    ctx, st = born(ratio=0.6, day=datetime.date(1067, 4, 1).toordinal())
    jm = st["ambitions"]["A"]["judged_m"]
    feb = datetime.date(1067, 5, 1).toordinal()
    key_day = we._ambition_day("A")
    month_step(ctx, st, feb)
    judged_on_1st = st["ambitions"]["A"]["judged_m"] != jm
    month_step(ctx, st, datetime.date(1067, 5, key_day).toordinal())
    check("it is judged on its realm's own day of the month (1..28), not before",
          (key_day == 1) == judged_on_1st and st["ambitions"]["A"]["judged_m"] != jm and 1 <= key_day <= 28)


# ------------------------------------------------------------------------- D

def _die(why, ctx, st, day=None, expect_log=None):
    got = "A" not in (st.get("ambitions") or {})
    last = (st.get("ambition_log") or [{}])[-1]
    check(f"abandoned when {why}", got and last.get("kind") == "abandoned"
          and (expect_log is None or expect_log in last.get("why", "")), str(last))


def section_death():
    print("D  death")
    # the cause lapses
    ctx, st = born(ratio=0.6)
    OPEN["v"] = []
    month_step(ctx, st, next_month_day(APRIL, 1))
    _die("the cause lapses", ctx, st, expect_log="cause")
    # a truce is minted
    ctx, st = born(ratio=0.6)
    ctx._truce = True
    month_step(ctx, st, next_month_day(APRIL, 1))
    _die("a truce is minted", ctx, st, expect_log="truce")
    # patience: the gap never closes
    ctx, st = born(ratio=0.55, vals=BOLD)
    pat = we.ambition_patience(BOLD)
    day, lived = APRIL, 0
    while "A" in st["ambitions"] and lived < 40:
        lived += 1
        day = next_month_day(APRIL, lived)
        RATIO["v"] = 0.55
        month_step(ctx, st, day)
    check("patience runs out after about the temper's months with the gap open",
          "A" not in st["ambitions"] and pat <= lived <= pat + 1
          and st["ambition_log"][-1]["why"] == "patience ran out", f"lived={lived} patience={pat}")
    ctx, st = born(ratio=0.55, vals=CAUTIOUS)
    patc = we.ambition_patience(CAUTIOUS)
    lived = 0
    while "A" in st["ambitions"] and lived < 60:
        lived += 1
        RATIO["v"] = 0.55
        month_step(ctx, st, next_month_day(APRIL, lived))
    check("the cautious, rational ruler holds on longer than the bold", lived > pat and patc <= lived <= patc + 1,
          f"{lived} vs {pat}")
    # patience holds while the gap closes
    ctx, st = born(ratio=0.45, vals=BOLD)
    for k in range(1, pat + 4):
        RATIO["v"] = 0.45 + 0.02 * k
        month_step(ctx, st, next_month_day(APRIL, k))
    check("patience does not run while the gap is closing (alive past the temper's months)",
          "A" in st["ambitions"], str(st["ambition_log"][-1]))
    # a marriage binds the houses
    import db.alliances as al
    real_bond = al.bond_between
    ctx, st = born(ratio=0.6)
    al.bond_between = lambda conn, a, b: {"a": "x", "b": "y", "kind": "married"}
    try:
        month_step(ctx, st, next_month_day(APRIL, 1))
    finally:
        al.bond_between = real_bond
    _die("a marriage binds the houses", ctx, st, expect_log="marriage")
    # the target becomes his ally (Argon: only a marriage was checked)
    real_allied = al.allied
    ctx, st = born(ratio=0.6)
    al.allied = lambda conn, a, b, ctx=None, wst=None: True
    al.bond_between = lambda conn, a, b: None
    try:
        month_step(ctx, st, next_month_day(APRIL, 1))
    finally:
        al.allied = real_allied
        al.bond_between = real_bond
    _die("the target becomes his ally", ctx, st, expect_log="ally")
    # arrears or debt
    ctx, st = born(ratio=0.6)
    ctx._judge_state = {"npc_debt": {"A": {"status": "indebted", "d": 900}}}
    month_step(ctx, st, next_month_day(APRIL, 1))
    _die("the ruler falls into debt", ctx, st, expect_log="debt")
    ctx, st = born(ratio=0.6)
    ctx._judge_state = {"wage_arrears": {"c1": {"by": "r_A", "owed": 40}}}
    month_step(ctx, st, next_month_day(APRIL, 1))
    _die("his household is in arrears", ctx, st, expect_log="debt")
    ctx, st = born(ratio=0.6)
    ctx._judge_state = {"npc_debt": {"A": {"status": "solvent", "d": 0}}}
    month_step(ctx, st, next_month_day(APRIL, 1))
    check("a solvent ruler with no arrears is not abandoned for money", "A" in st["ambitions"])
    # one liege
    ctx, st = born(ratio=0.6)
    ctx._liege["D"] = "A"
    month_step(ctx, st, next_month_day(APRIL, 1))
    _die("both realms come under one liege", ctx, st, expect_log="liege")
    # the target loses all land
    ctx, st = born(ratio=0.6)
    ctx._counties["D"] = []
    month_step(ctx, st, next_month_day(APRIL, 1))
    _die("the target holds no land", ctx, st, expect_log="land")
    # the player takes the title
    ctx, st = born(ratio=0.6)
    PLAYER["v"] = ("r_A", "A")
    month_step(ctx, st, next_month_day(APRIL, 1))
    _die("the player holds the banner", ctx, st)
    # the ruler dies; his heir sits
    ctx, st = born(ratio=0.6)
    ctx._ruler["A"] = "heir_A"
    ROLL["v"] = 0.0
    month_step(ctx, st, next_month_day(APRIL, 1))
    a = st["ambitions"].get("A")
    check("an heir who takes it up keeps the ambition under his own name, and the court remembers",
          a and a["ruler"] == "heir_A" and TAKEN_UP == [("A", "heir_A")]
          and any(e["kind"] == "heir" for e in st["ambition_log"]), f"{a} {TAKEN_UP}")
    ctx, st = born(ratio=0.6)
    ctx._ruler["A"] = "heir_A"
    ROLL["v"] = 0.9999
    month_step(ctx, st, next_month_day(APRIL, 1))
    _die("the heir lets it lie", ctx, st, expect_log="heir")
    check("... and no deed is made for a war he let lie", TAKEN_UP == [])
    # a vacant title holds the ambition for the heir
    ctx, st = born(ratio=0.6)
    del ctx._ruler["A"]
    month_step(ctx, st, next_month_day(APRIL, 1))
    check("no holder yet: the ambition waits for an heir", "A" in st["ambitions"])
    # an ambition ended is gone for good
    ctx, st = born(ratio=0.6)
    we._ambition_end(st, "A", APRIL, "abandoned", "test")
    check("ending twice is a no-op", we._ambition_end(st, "A", APRIL, "abandoned", "test") is None
          and not st["ambitions"])


# ------------------------------------------------------------------------- E

def section_replay():
    print("E  determinism and catch-up")
    horizon = 200

    def dice(key):
        # a keyed hash, but the weekly cause roll lands on every 11th day so the run forms things
        if key.startswith("war_declare|") and int(key.rsplit("|", 1)[1]) % 11 == 0:
            return 0.0
        return REAL["h01"](key)

    def run(round_trip):
        reset()
        we.h01 = dice
        ctx = Ctx()
        RATIO["v"] = 0.6
        st = {}
        for k in range(horizon):
            day = APRIL + k
            ctx.day_ord = day
            if round_trip:
                st = json.loads(json.dumps(st))
            weekly(ctx, st, day)
            we._ambition_pass(None, st, day, [], ctx)
            # the world drifts: the chest fills and the strength grows a little each week
            if k % 7 == 0:
                RATIO["v"] = min(0.9, RATIO["v"] + 0.012)
        we.h01 = lambda key: REAL["h01"](key) if ROLL["v"] is None else ROLL["v"]
        return json.dumps(st, sort_keys=True), list(DECLARED)

    a1 = run(False)
    a2 = run(False)
    b1 = run(True)
    check("the same days give the same store, log and declarations", a1 == a2)
    check("a month played day by day (saved and reloaded each day) equals one jump", a1 == b1)
    st_json = json.loads(a1[0])
    check("the run really formed and spent an ambition (the probe is not vacuous)",
          bool(st_json.get("ambition_log")), a1[0][:300])
    check("the store is plain JSON", json.loads(json.dumps(st_json)) == st_json)


# ------------------------------------------------------------------------- F

def section_hooks():
    print("F  the chest goal and the read hooks")
    ctx, st = born(ratio=0.5)
    goals = we.ambition_goals(st)
    a = we.ambition_of(st, "A")
    check("ambition_goals names the chest goal of every standing ambition",
          goals == {"A": a["chest_goal_d"]} and a["chest_goal_d"] > we.war_chest_need(1000))
    a["target_top"] = "ZZ"
    check("ambition_of returns a copy (a reader cannot write the store)",
          st["ambitions"]["A"]["target_top"] == "D")
    check("a realm with none reads None; no state reads None; goals of nothing are empty",
          we.ambition_of(st, "D") is None and we.ambition_of(None, "A") is None
          and we.ambition_goals({}) == {} and we.ambition_goals(None) == {})
    need = ruler_ai.war_chest_of(1000)
    check("war_chest_of keeps the declaration gate when no ambition stands",
          ruler_ai.war_chest_of(1000, 0) == need and ruler_ai.war_chest_of(0) == 0)
    check("war_chest_of takes the ambition's goal when it is the larger",
          ruler_ai.war_chest_of(1000, need * 3) == need * 3
          and ruler_ai.war_chest_of(1000, 5) == need and ruler_ai.war_chest_of(0, 777) == 777)
    vals = {"rationality": 0, "greed": 0}
    rest = ruler_ai.reserve_of(vals, 100, 0, ruler_ai.war_chest_of(1000))
    held = ruler_ai.reserve_of(vals, 100, 0, ruler_ai.war_chest_of(1000, a["chest_goal_d"]))
    check("an ambition raises the ruler's reserve, so his works wait on the war",
          held == a["chest_goal_d"] > rest, f"{held} vs {rest}")
    fin = {"ruler_ai": {"rulers": {"A": {"chest_goal": 4321}}}}
    check("chest_goal_of reads back what month() recorded (for npc_sinks)",
          ruler_ai.chest_goal_of(fin, "A") == 4321 and ruler_ai.chest_goal_of(fin, "B") == 0
          and ruler_ai.chest_goal_of({}, "A") == 0 and ruler_ai.chest_goal_of(None, "A") == 0)


# ------------------------------------------------------------------------- G

def section_world():
    """A world copy: a real marriage and a real vassalage end a real ambition, and
    the store round-trips through the war state column."""
    print("G  on a world copy")
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("  SKIP: no SOVEREIGN_WORLD_DIR (run through run_probes.py)")
        return
    import kuzu
    from db import world_paths
    from db import alliances
    # the stubs of B-F off: this section runs the real reads
    for k, v in REAL.items():
        if k == "war_catalog.get":
            we.war_catalog.get = v
        elif k == "war_catalog.all_ids":
            we.war_catalog.all_ids = v
        elif k == "fe._load_state":
            finance_engine._load_state = v
        else:
            setattr(we, k, v)
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        _world(conn, alliances)
    finally:
        del conn
        db.close()


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _world(conn, alliances):
    we._configured["done"] = False
    we.configure(conn)
    row = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0][0].toordinal() if row and row[0][0] else APRIL
    we._EVAL_CACHE.clear()
    ctx0 = we.WarContext(conn, today)
    tops = []
    seen = set()
    for e in sorted(we._evaluators(conn)):
        r = ctx0.ruler_of(e)
        if not r or r in seen or ctx0.strength(e) <= 0 or not ctx0.counties(e):
            continue
        if alliances.realm_key(conn, e) != e:
            continue
        tops.append(e)
        seen.add(r)
    if len(tops) < 2:
        print(f"  SKIP: only {len(tops)} independent realms with a ruler in this world")
        return
    A, D = tops[0], tops[1]
    ra, rd = ctx0.ruler_of(A), ctx0.ruler_of(D)
    pid = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
    if pid and pid[0][0] in (ra, rd):
        print("  SKIP: a realm in this world is the player's")
        return
    ctx = we.WarContext(conn, today)
    state = {"ambitions": {A: {"target_top": D, "cause": "cb_de_jure", "since": today - 60,
                                "stage": "chest", "stage_since": today - 60,
                                "chest_goal_d": 12345, "host_goal": 900, "sought": [], "signs": {},
                                "why": ["chest"], "ruler": ra, "judged_m": 0,
                                "best_gap": 1.0, "progress_m": 0, "patience_m": 12}}}
    # the store rides the war state column
    we._save_state(conn, state)
    back = we._load_state(conn)
    check("the store round-trips through the war state column",
          we.ambition_of(back, A) == we.ambition_of(state, A) and we.ambition_goals(back) == {A: 12345})
    # the cause roll is not under test: judge the standing ambition's ends only.
    # A real marriage binds the two houses.
    for x, y in ((ra, rd), (rd, ra)):
        conn.execute("MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
                     "CREATE (x)-[:MARRIED_TO]->(y)", {"x": x, "y": y})
    alliances.invalidate()
    d = datetime.date.fromordinal(today)
    m_idx = d.year * 12 + d.month
    amb = state["ambitions"][A]
    we._ambition_month(conn, ctx, state, A, amb, today, m_idx, [], [])
    last = (state.get("ambition_log") or [{}])[-1]
    check("a real marriage between the houses ends the ambition",
          A not in state["ambitions"] and last.get("why") == "a marriage binds the houses", str(last))
    for x, y in ((ra, rd), (rd, ra)):
        conn.execute("MATCH (x:Character {id: $x})-[m:MARRIED_TO]->(y:Character {id: $y}) DELETE m",
                     {"x": x, "y": y})
    alliances.invalidate()
    # a real vassalage puts both under one liege
    state["ambitions"] = {A: dict(amb, judged_m=0)}
    conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                 "CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)", {"a": D, "b": A})
    we._EVAL_CACHE.clear()
    ctx = we.WarContext(conn, today)
    we._ambition_month(conn, ctx, state, A, state["ambitions"][A], today, m_idx, [], [])
    last = (state.get("ambition_log") or [{}])[-1]
    check("a real vassalage (one liege over both) ends the ambition",
          A not in state["ambitions"] and last.get("why") == "one liege", str(last))
    conn.execute("MATCH (a:TitleNode {id: $a})-[r:DE_FACTO_VASSAL_OF]->(b:TitleNode {id: $b}) DELETE r",
                 {"a": D, "b": A})
    we._save_state(conn, {})
    we._EVAL_CACHE.clear()
    _world_review(conn, today, A, D, ra)


def _world_review(conn, today, A, D, ra):
    """Argon's war-ambition P2 review (10-26) on the real reads: the war chest is the gold of EVERY
    title the ruler holds, and the heir's oath is a private, witnessed deed in readable words."""
    held = [r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id",
        {"c": ra})]
    others = [t for t in held if t != A]
    if others:
        before = we.WarContext(conn, today).gold(A)
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = coalesce(t.gold, 0) + 777",
                     {"t": others[0]})
        after = we.WarContext(conn, today).gold(A)
        want = sum(int(r[0]) for r in _rows(
            conn, "MATCH (t:TitleNode) WHERE t.id IN $i RETURN coalesce(t.gold, 0)", {"i": held}))
        check("the war chest is the gold of every title the ruler holds, not the top title's alone",
              after - before == 777 and after == want, f"{before} {after} {want}")
    else:
        print("  SKIP: the ruler holds one title only (the chest sum is not distinguishable)")
    amb = {"cause": "cb_de_jure"}
    ctx = we.WarContext(conn, today)
    did = we._ambition_taken_up_deed(conn, ctx, A, D, amb, ra, today)
    row = _rows(conn, "MATCH (d:Deed {id: $i}) RETURN d.minute, d.facts, d.since_year, d.kind",
                {"i": did}) if did else []
    check("the heir's oath is a deed, stamped with the simulated day and in the heralds' words",
          bool(row) and int(row[0][0]) == today * 1440
          and "cb_" not in (row[0][1] or "") and (row[0][1] or "").strip() != ""
          and int(row[0][2]) == datetime.date.fromordinal(today).year, str(row))
    council = [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $h "
              "AND coalesce(c.is_dead, false) = false RETURN c.id", {"h": ra})]
    if council and did:
        knowers = {r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed {id: $i}) RETURN c.id", {"i": did})}
        check("his sitting council witnessed it", set(council) <= knowers, f"{council} {knowers}")
    from db import deed_catalog
    check("the deed is private: no herald cries the secret war",
          deed_catalog.CATALOG["ambition_taken_up"].publicity == "private")


def main():
    print("=== war_ambition_probe ===")
    # section G needs the real deed hook back; B-E run with it stubbed
    section_pure()
    section_birth()
    section_month()
    section_death()
    section_replay()
    section_hooks()
    section_world()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
