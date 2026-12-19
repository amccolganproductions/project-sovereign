"""
Idle render probe - the idle decision's USER MESSAGE (idle prompt v2,
2026-10-06; plans/idle_prompt_v2.md, section C).

`db/idle_render.render(ctx, licence_text, feed_text, physician_text)` turns the
snapshot ctx into headed prose, and `idle_engine._decide_llm` puts it after the
static rules. The static text NAMES that message's headings and says which
choices ride at its end, so the two have to stay in step - and nothing but a
probe will notice when they drift. This one is PURE: synthetic ctx dicts, the
real renderer and the real constants, a fake client for the one thing that
only `_decide_llm` knows (who is offered `feed` and the physician). It needs no
world and opens none.

It pins:

  H  THE HEADINGS the rules name appear where they should: THE MOMENT, WHERE
     YOU STAND, THE PEOPLE BESIDE YOU and YOUR SCHEME ALWAYS print, with their
     plain negatives when there is nothing to say; the others print only when
     they have something; every heading the static text names is a heading
     the renderer prints.
  A  AGE: 12 sees no drink, no adult choice, no licence; 13 sees only the
     drink; 15 still no adult choice; 16 and up see all of them and the
     licence; an age nobody knows (None) sees none of it, drink included.
  C  THE CHOICES per soul: a vampire is offered `feed` (and no one else is),
     a physician offer names the physician in the tail (and no one else's
     message does), a scheme in motion offers press_scheme and not
     begin_scheme, a grudge with no scheme offers begin_scheme, a courtship
     withholds begin_courtship, and the static prefix is byte-identical for
     every soul.
  P  THE PERSON LINE: desire is told for every soul she knows - kin or not,
     neutral included, and what they feel for her - and never for a stranger;
     the lord's kin tie rides his line; a person who lives beyond the keep is
     never listed under ELSEWHERE WITHIN REACH; the faith speaks in its own
     words; the literal "None" never reaches the model.
  M  THE MENU AND THE ENGINE AGREE: every intent offered anywhere (the static
     menu, the schema's enum, the tail) is one the engine accepts - an INTENT,
     or an alias that maps into INTENTS - and every intent a soul can choose
     is offered somewhere.

Run through the runner (no world is needed, but it hands one anyway):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe idle_render_probe
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import idle_engine as ie                   # noqa: E402
from db import idle_render as ir                   # noqa: E402
from db import religion_catalog as rc              # noqa: E402
from db.ages import CHILD_AGE, ROMANCE_MIN        # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    msg = name + (f" ({detail})" if detail and not cond else "")
    (PASSED if cond else FAILED).append(msg)
    print(("PASS " if cond else "FAIL ") + msg, flush=True)


STATIC = ie.IDLE_STATIC_RULES + ie.IDLE_STATIC_SCHEMA
LICENCE = ie.IDLE_ADULT_LICENCE
FEED = ie.FEED_CHOICE_TEXT
PHYS = ie.PHYSICIAN_CHOICE_TEXT.format(name="Wystan Leech")
ADULT_CHOICES = {"private_release", "seek_intimacy", "begin_courtship",
                 "flirt"}
FURTHER = "FURTHER CHOICES FOR YOU"


# ----------------------------------------------------------------------------
# Synthetic ctx dicts - the snapshot's keys, with made-up people
# ----------------------------------------------------------------------------

def feel(op="slightly friendly", tr=None, fe=None, at=None):
    return {"opinion": op, "trust": tr, "fear": fe, "attraction": at}


def person(name="Sigrun Mason", **o):
    p = {"cid": "p_" + str(name).replace(" ", "_"), "name": name, "shown": name,
         "stranger": False, "is_guest": False, "age_word": "about forty",
         "sex": "Female", "station": "laundress", "rank": "low",
         "noble": False, "rank_rel": "beneath you", "commandable": False,
         "commandable_why": None, "ties": [], "married_to": None,
         "feel": feel(), "their_regard": {"opinion": "slightly friendly",
                                          "trust": None, "fear": None,
                                          "attraction": None},
         "recollection": None, "known": [], "activity": "folding linen",
         "posture": "standing", "asleep": False, "busy": False,
         "strain": "", "in_keep": True, "seekable": True}
    p.update(o)
    return p


def lord(**o):
    p = {"cid": "p_lord", "name": "Ketil", "shown": "Ketil",
         "stranger": False, "is_lord": True, "station": "the lord",
         "rank_rel": "outranks you", "ties": [{"kind": "lord",
                                               "word": "your lord"}],
         "feel": feel("friendly / warm", fe="indifferent"),
         "beside_you": False, "holding_an_audience": False, "known": []}
    p.update(o)
    return p


def ctx(age=30, **o):
    c = {"cid": "c_self", "name": "Aldith Ashby", "sex": "Female", "age": age,
         "role": "huntsman", "rank_word": "a commoner",
         "clock": {"hhmm": "2:30 PM", "phase": "afternoon", "hour": 14},
         "world_date": "1 January 1066", "special_day": None,
         "next_meal": None, "shift_end_hour": None, "council_upcoming": None,
         "room_name": "The Council Hall", "keep_name": "Cinderfall Keep",
         "room_owner": None, "room_public": True, "light_line": None,
         "light_level": "lit", "posture": "standing", "ailments": [],
         "held": False, "traits": ["Brave (You do not flinch)"],
         "trait_play": [{"trait": "Brave", "hidden": False,
                         "line": "You do not flinch."}],
         "personality": "Quick and blunt.", "values": ["Patient"],
         "shortfalls": [], "faith_moral": None, "secret": None,
         "goals": ["to breed hounds"], "likes": [], "dislikes": [],
         "wound": None, "never_would": None, "stress": 10, "wants": [],
         "current_mood": None,
         "people_lines": {"beside": [], "elsewhere": [], "more_beside": 0,
                          "more_elsewhere": 0},
         "away_lines": [], "far_lines": [], "player_co_present": False,
         "scheme": None, "courtship": None, "grudge": None,
         "player_grudge": False, "is_vampire": False, "physician": None,
         "note_from_earlier": None, "memories_recent": [],
         "memories_older": [], "news": [], "reach_rows": [], "reach": [],
         "council": None, "letter_line": None}
    c.update(o)
    return c


def out_of(c, vampire=None, phys=None):
    """The whole user message, the way `_decide_llm` assembles it."""
    vamp = c.get("is_vampire") if vampire is None else vampire
    return ir.render(c, licence_text=LICENCE,
                     feed_text=FEED if vamp else "",
                     physician_text=(PHYS if (phys if phys is not None
                                              else c.get("physician"))
                                     else ""))


def sections(text):
    """{heading: body} - sections are joined by a blank line, and each one
    leads with its own all-caps heading line."""
    out = {}
    for block in re.split(r"\n{2,}", text):
        head, _, body = block.strip("\n").partition("\n")
        out[head.strip()] = body
    return out


def offered(text):
    """The intents a message's FURTHER CHOICES block offers: `- name:` lines."""
    if FURTHER not in text:
        return set()
    tail = text.split(FURTHER, 1)[1]
    return set(re.findall(r"(?m)^- ([a-z_]+):", tail))


# ----------------------------------------------------------------------------
# H - the headings
# ----------------------------------------------------------------------------
print("\n--- H: the headings ---")
bare = out_of(ctx(age=30, clock=None, room_name=None, world_date=None))
sec = sections(bare)
check("H1 THE MOMENT, WHERE YOU STAND, THE PEOPLE BESIDE YOU and YOUR SCHEME "
      "print even when the ctx has nothing to say",
      all(h in sec for h in ("THE MOMENT", "WHERE YOU STAND",
                             "THE PEOPLE BESIDE YOU", "YOUR SCHEME")),
      str(list(sec)))
check("H2 ...each with its plain negative: no one beside you and the lord not "
      "here; no scheme; somewhere she cannot name",
      "No one is beside you." in sec["THE PEOPLE BESIDE YOU"]
      and "The lord is not here." in sec["THE PEOPLE BESIDE YOU"]
      and sec["YOUR SCHEME"].strip() == "No scheme is in motion."
      and "cannot name" in sec["WHERE YOU STAND"], str(sec))
check("H3 ...in the order the plan lays them down",
      list(sec)[:2] == ["THE MOMENT", "WHERE YOU STAND"]
      and list(sec).index("THE PEOPLE BESIDE YOU")
      < list(sec).index("YOUR SCHEME"), str(list(sec)))
check("H4 the sections that have nothing to say are left out, not printed "
      "empty (nothing to remember, no one elsewhere, no note, no feet)",
      not any(h in sec for h in (
          "ELSEWHERE WITHIN REACH", "AWAY AND FAR", "YOUR NOTE",
          "WHAT YOU REMEMBER", "WHAT YOU KNOW OF OTHERS",
          "WHERE YOUR FEET CAN TAKE YOU", "YOUR BODY AND HEART",
          "THE COUNCIL YOU JUST SAT AT", "YOUR LAST TALK",
          "A LETTER IN YOUR HAND")), str(list(sec)))

full = ctx(
    age=30, wants=["You are hungry."], current_mood="wistful",
    people_lines={"beside": [person("Sigrun Mason")],
                  "elsewhere": [person("Alan Sawyer"), lord()],
                  "more_beside": 0, "more_elsewhere": 0},
    away_lines=[{"name": "Gilbert Turner", "station": "reeve",
                 "back_in": "back in about 2 days"}],
    far_lines=[{"name": "Eadgyth of Wick", "station": None, "tie": None}],
    note_from_earlier={"text": "Find the lord.", "hours_ago": 3},
    memories_recent=[{"text": "I sat with Sarra.", "dated": "(1 Jan) x",
                      "count": 1}],
    news=["(1 January 1066) Edith wept."],
    reach_rows=[{"name": "Great Hall", "kind": "meal", "hint": "the board"}],
    council={"matter": "the roads", "verdict": "carried"},
    letter_line="A letter lies in your hand.",
    last_talk_rendered="You spoke with Sarra.")
fsec = sections(out_of(full))
NAMED = ("YOUR BODY AND HEART", "THE PEOPLE BESIDE YOU",
         "ELSEWHERE WITHIN REACH", "WHAT YOU KNOW OF OTHERS",
         "WHERE YOUR FEET CAN TAKE YOU", "YOUR NOTE", "AWAY", "FAR FROM HERE")
check("H5 every heading the static text names is in the static text, and a "
      "full ctx prints it in the message (AWAY and FAR FROM HERE as the two "
      "labelled lists under AWAY AND FAR)",
      all(h in STATIC for h in NAMED)
      and all(h in fsec for h in NAMED[:6])
      and "AWAY AND FAR" in fsec
      and "AWAY — travelling" in fsec["AWAY AND FAR"]
      and "FAR FROM HERE —" in fsec["AWAY AND FAR"],
      str([h for h in NAMED if h not in STATIC]) + str(list(fsec)))
check("H6 the headings the renderer owns are the ones the static text names "
      "(a heading renamed in one and not the other is caught here)",
      all(getattr(ir, "H_" + k) in STATIC
          for k in ("BODY", "BESIDE", "ELSEWHERE", "KNOW", "FEET")),
      str([getattr(ir, "H_" + k) for k in ("BODY", "BESIDE", "ELSEWHERE",
                                           "KNOW", "FEET")
           if getattr(ir, "H_" + k) not in STATIC]))
check("H7 the schema points at the per-soul choices by the heading the "
      "renderer prints", FURTHER in ie.IDLE_STATIC_SCHEMA)

# ----------------------------------------------------------------------------
# A - age
# ----------------------------------------------------------------------------
print("\n--- A: age ---")
LICENCE_HEAD = LICENCE[:40]


def facts_at(age):
    t = out_of(ctx(age=age))
    got = offered(t)
    return t, got, ("seek_drink" in got), bool(got & ADULT_CHOICES), \
        (LICENCE_HEAD in t)


t12, g12, d12, a12, l12 = facts_at(12)
check("A1 age 12: no drink, no adult choice, no licence - and no FURTHER "
      "CHOICES block at all", not d12 and not a12 and not l12
      and FURTHER not in t12, str(g12))
t13, g13, d13, a13, l13 = facts_at(CHILD_AGE)
check(f"A2 age {CHILD_AGE} (the age Drunkard can first be rolled): the drink "
      "and nothing else", g13 == {"seek_drink"} and not l13, str(g13))
t14, g14, d14, a14, l14 = facts_at(14)
check("A3 age 14: seek_drink only, no adult choice, no licence",
      g14 == {"seek_drink"} and not l14, str(g14))
t15, g15, d15, a15, l15 = facts_at(ROMANCE_MIN - 1)
check(f"A4 age {ROMANCE_MIN - 1}: still no adult choice, no licence",
      not a15 and not l15, str(g15))
t16, g16, d16, a16, l16 = facts_at(ROMANCE_MIN)
check(f"A5 age {ROMANCE_MIN}: the drink, all three adult choices, the licence",
      d16 and ADULT_CHOICES <= g16 and l16, str(g16))
t30, g30, d30, a30, l30 = facts_at(30)
check("A6 age 30: all adult choices and the licence", d30
      and ADULT_CHOICES <= g30 and l30, str(g30))
tN, gN, dN, aN, lN = facts_at(None)
check("A7 an age nobody knows reads as a child's: nothing adult, no drink, "
      "no licence", not dN and not aN and not lN and FURTHER not in tN,
      str(gN))
check("A8 `flirt` is built (FLIRT_READY) and is offered only to the grown: "
      "ROMANCE_MIN (18) and up see it; 15, 14, 12 and an unknown age never do",
      ir.FLIRT_READY is True and "flirt" in g16 and "flirt" in g30
      and "flirt" not in g15 and "flirt" not in g14 and "flirt" not in g13
      and "flirt" not in g12 and "flirt" not in gN
      and "flirt" in ie.INTENTS)
check("A9 the licence and the adult choices are the user message's, never the "
      "static prefix's (a child reads the prefix)",
      LICENCE_HEAD not in STATIC
      and not any(f"- {n}:" in STATIC for n in ADULT_CHOICES | {"seek_drink"}))

# ----------------------------------------------------------------------------
# C - the choices per soul
# ----------------------------------------------------------------------------
print("\n--- C: the choices per soul ---")
check("C1 a vampire is offered feed, under FURTHER CHOICES FOR YOU; a mortal "
      "is not",
      FEED.strip() in out_of(ctx(is_vampire=True))
      and "feed" in offered(out_of(ctx(is_vampire=True)))
      and "feed" not in offered(out_of(ctx())) and FEED[:30] not in
      out_of(ctx()))
check("C2 ...and feed_kind, the key it adds, is never in a mortal's message "
      "nor in the static prefix", "feed_kind" not in out_of(ctx())
      and "feed_kind" not in STATIC)

tp = out_of(ctx(physician={"cid": "dr", "name": "Wystan Leech"}))
check("C3 a physician offer names the physician in the tail, under FURTHER "
      "CHOICES FOR YOU; without an offer his name and the choice are "
      "nowhere",
      PHYS in tp and "seek_physician" in offered(tp)
      and tp.index(FURTHER) < tp.index(PHYS)
      and "seek_physician" not in out_of(ctx())
      and "Wystan Leech" not in out_of(ctx()))
check("C3b ...even to a child, who may be sick (the physician is no adult "
      "choice)", "seek_physician" in offered(
          out_of(ctx(age=9, physician={"cid": "dr", "name": "Wystan Leech"}))))

scheme = {"kind": "feud", "target": "Aline Green", "days_since": 2,
          "next_beat": {"what": "a rumour is spread", "in_days": 1}}
ts = out_of(ctx(scheme=scheme, grudge={"cid": "g", "name": "Aline Green"}))
check("C4 a scheme in motion: press_scheme is offered and begin_scheme is "
      "not (even with the grudge still on her heart)",
      "press_scheme" in offered(ts) and "begin_scheme" not in offered(ts)
      and "You are working a feud against Aline Green" in ts, str(offered(ts)))
tg = out_of(ctx(grudge={"cid": "g", "name": "Aline Green"}))
check("C5 a grudge with no scheme: begin_scheme is offered, press_scheme is "
      "not", "begin_scheme" in offered(tg)
      and "press_scheme" not in offered(tg), str(offered(tg)))
tpg = out_of(ctx(player_grudge=True))
check("C5b a grudge against the lord counts too",
      "begin_scheme" in offered(tpg), str(offered(tpg)))
tn = out_of(ctx())
check("C6 neither a grudge nor a scheme: neither is offered",
      not (offered(tn) & {"begin_scheme", "press_scheme"}), str(offered(tn)))
tc = out_of(ctx(courtship={"with": "Sarra of Cinderfall", "role": "courter",
                           "dates_so_far": 2}))
check("C7 a courtship in motion: begin_courtship is withheld (the other adult "
      "choices stay), and YOUR SCHEME says who she is courting; without one "
      "it is offered",
      "begin_courtship" not in offered(tc)
      and {"private_release", "seek_intimacy"} <= offered(tc)
      and "You are courting Sarra of Cinderfall" in sections(tc)["YOUR SCHEME"]
      and "begin_courtship" in offered(out_of(ctx())))
check("C8 `press_scheme` is an alias of the engine's `advance_plot`, and "
      "begin_scheme is an intent of its own",
      ie.normalize_intent("press_scheme") == "advance_plot"
      and "begin_scheme" in ie.INTENTS and "advance_plot" in ie.INTENTS)


# The static prefix: byte-identical for every soul, through the real caller.
class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = None


class _Resp:
    def __init__(self, content):
        self.choices = [type("C", (), {"message": _Msg(content)})()]


SENT = []


class _Client:
    def __init__(self, reply='{"reasoning": "r", "intent": "brood", '
                             '"target": null, "doing": "waits", '
                             '"again_min": 30}'):
        outer = self

        class _Comp:
            def create(self_, **kw):
                SENT.append(kw["messages"])
                return _Resp(outer.reply)

        self.reply = reply
        self.chat = type("Chat", (), {"completions": _Comp()})()


souls = [ctx(age=30, name="Aldith Ashby"),
         ctx(age=9, name="Wynflaed Cook", room_name="The Kitchen"),
         ctx(age=None, name="Osric Reeve", room_name="The Gaol"),
         ctx(age=44, name="Ketil's Aunt", is_vampire=True,
             room_name="The Solar"),
         ctx(age=30, name="Hild Green", physician={"cid": "dr",
                                                   "name": "Wystan Leech"},
             scheme=scheme)]
SENT.clear()
ran = True
try:
    for c in souls:
        ie._decide_llm(_Client(), c)
except Exception as exc:
    ran = False
    print("   _decide_llm failed:", repr(exc))
check("C9 _decide_llm runs on synthetic souls", ran and len(SENT) == len(souls))
if ran and len(SENT) == len(souls):
    systems = [m[0]["content"] for m in SENT]
    users = [m[1]["content"] for m in SENT]
    check("C10 the static prefix is byte-identical for every soul and is "
          "exactly IDLE_STATIC_RULES + IDLE_STATIC_SCHEMA",
          all(s == STATIC for s in systems), str([len(s) for s in systems]))
    check("C11 ...and no soul's name or room is in it",
          not any(x in STATIC for c in souls
                  for x in (c["name"], c["room_name"])))
    check("C12 through _decide_llm itself: only the vampire's message offers "
          "feed, only the sick soul's names the physician, only the adult "
          "souls read the licence",
          [FEED.strip() in u for u in users] == [False, False, False, True,
                                                 False]
          and [PHYS in u for u in users] == [False, False, False, False,
                                             True]
          and [LICENCE_HEAD in u for u in users] == [True, False, False,
                                                     True, True],
          str([(FEED.strip() in u, PHYS in u, LICENCE_HEAD in u)
               for u in users]))

# ----------------------------------------------------------------------------
# PL - the plot (C2): YOUR PLOT in words only, and the plot verbs per gate
# ----------------------------------------------------------------------------
print("\n--- PL: the plot ---")
PLOT = {"plot_id": "pl1", "my_role": "leader", "my_job": "food",
        "kind": "kill", "aim": "poison", "state": "brewing",
        "leader_shown": "Aldith Ashby", "target_shown": "Ketil",
        "recruits": [{"shown": "Osric Reeve", "job": "food"},
                     {"shown": "Hild Green", "job": "hand"}],
        "supporter_count_word": "one quiet backer",
        "ripeness_word": "gathering", "is_ripe": False,
        "missing_need": "needs a voice on the council", "odds_word": "slim",
        "risk_word": "guarded", "can_strike": False,
        "strike_mode": "not_ripe"}
PL_TARGETS = {
    "begin_plot": [{"cid": "t1", "name": "Ketil", "shown": "the lord",
                    "is_player": True, "motives": ["grudge"]},
                   {"cid": "t2", "name": "Edda Thorne", "shown": "a tall woman",
                    "is_player": False, "motives": ["marriage"]}],
    "recruit": [{"cid": "r1", "name": "Osric", "shown": "Osric Reeve",
                 "post": "reeve", "is_player": False}],
    "seek_support": [{"cid": "s1", "name": "Wyn", "shown": "Wyn Cook",
                      "post": "cook", "is_player": False}]}
none_t = out_of(ctx(age=30))
check("PL1 no plot: no YOUR PLOT section, YOUR SCHEME unchanged, no plot verb",
      "YOUR PLOT" not in sections(none_t)
      and sections(none_t)["YOUR SCHEME"].strip() == "No scheme is in motion."
      and not (offered(none_t) & set(ie.PLOT_INTENTS)))
tl = out_of(ctx(age=30, plot=PLOT, plot_choices=("recruit", "abandon_plot"),
                plot_targets=PL_TARGETS))
sl = sections(tl)
body = sl.get("YOUR PLOT", "")
check("PL2 a leader's YOUR PLOT: after YOUR SCHEME, who, how, the sworn with "
      "their posts, the backers, ripeness, what is missing, odds and risk",
      list(sl).index("YOUR PLOT") == list(sl).index("YOUR SCHEME") + 1
      and "You lead a plot against Ketil to see them dead, by poison." in body
      and "Sworn to it: Osric Reeve (near the food), Hild Green (a willing "
          "hand)." in body
      and "Backing it quietly: one quiet backer." in body
      and "It is not yet ripe." in body
      and "Before it can strike, it still wants a voice on the council." in body
      and "Its chance of success: slim." in body
      and "The danger of its being found out: guarded." in body, body)
check("PL3 ...in words only: not a digit in the whole section",
      body and not re.search(r"\d", body), body)
rview = out_of(ctx(age=30, plot=dict(PLOT, my_role="recruit"),
                   plot_choices=(), plot_targets={}))
check("PL4 a sworn recruit's view: told whose plot it is, offered NO plot verb",
      "You are sworn into Aldith Ashby's plot against Ketil to see them dead, "
      "by poison." in sections(rview)["YOUR PLOT"]
      and not (offered(rview) & set(ie.PLOT_INTENTS)))
check("PL5 only the verbs whose gate holds are offered (this leader: recruit "
      "and abandon_plot, not strike_plot / seek_support / begin_plot)",
      offered(tl) & set(ie.PLOT_INTENTS) == {"recruit", "abandon_plot"}
      and "Osric Reeve (reeve)" in tl, str(offered(tl)))
check("PL6 a ripe plot offers strike_plot, worded by its means (poison / "
      "blade by day or by night / council)",
      all(w in out_of(ctx(age=30, plot=dict(PLOT, **kw),
                          plot_choices=("strike_plot",),
                          plot_targets={}))
          for kw, w in (({"aim": "poison"}, "The poison goes into Ketil's "
                                            "food or cup."),
                        ({"aim": "blade", "strike_mode": "ambush_now"},
                         "You fall on Ketil."),
                        ({"aim": "blade", "strike_mode": "arm_night"},
                         "You will wait for night and take them in their "
                         "bed."),
                        ({"kind": "undermine", "aim": "council"},
                         "You bring it to the vote."))))
tb = out_of(ctx(age=30, plot=None, plot_choices=("begin_plot",),
                plot_targets=PL_TARGETS, grudge={"cid": "g", "name": "X"}))
check("PL7 begin_plot names those offered by their perceived names and "
      "takes begin_scheme's place; seek_support names its candidates",
      "begin_plot" in offered(tb) and "begin_scheme" not in offered(tb)
      and "the lord or a tall woman" in tb
      and "Edda Thorne" not in tb
      and "Wyn Cook (cook)" in out_of(ctx(
          age=30, plot=PLOT, plot_choices=("seek_support",),
          plot_targets=PL_TARGETS)))
check("PL8 a verb offered with nobody to name is not printed",
      "recruit" not in offered(out_of(ctx(
          age=30, plot=PLOT, plot_choices=("recruit",), plot_targets={}))))
tk = out_of(ctx(age=30, plot=PLOT, known_plots=[
    {"plot_id": "pl1", "my_role": "leader", "kind": "kill", "state": "brewing",
     "target_shown": "Ketil", "leader_shown": "Aldith Ashby"},
    {"plot_id": "pl2", "my_role": "", "kind": "kill", "state": "brewing",
     "target_shown": "Edda", "leader_shown": "Osric"}]))
check("PL9 the plot the soul stands in is not told twice under WHAT YOU "
      "KNOW OF OTHERS; another plot it knows still is",
      "plots against Edda" in sections(tk)["WHAT YOU KNOW OF OTHERS"]
      and "plotting against Ketil" not in sections(tk)["WHAT YOU KNOW OF OTHERS"],
      str(sections(tk).get("WHAT YOU KNOW OF OTHERS")))
check("PL10 the five plot verbs are INTENTS; 'abandon' folds to abandon_plot "
      "and the crime's 'strike' is NOT aliased",
      all(i in ie.INTENTS for i in ie.PLOT_INTENTS)
      and ie.normalize_intent("abandon") == "abandon_plot"
      and ie.normalize_intent("strike") == "strike")


def decide(reply_intent, target, **o):
    return ie._decide_llm(_Client(
        '{"reasoning": "r", "intent": "%s", "target": %s, "doing": "x"}'
        % (reply_intent, '"%s"' % target if target else "null")),
        ctx(age=30, **o))


def_ = dict(plot=PLOT, plot_choices=("recruit", "strike_plot", "abandon_plot"),
            plot_targets=PL_TARGETS, crime_choices=["strike"],
            co_present=[person("Cutter", cid="m1")],
            crime_marks={"strike": [{"cid": "m1", "name": "Cutter"}]})
d1 = decide("recruit", "Osric Reeve", **def_)
d2 = decide("recruit", "Somebody Else", **def_)
d3 = decide("begin_plot", "the lord", **def_)
d4 = decide("strike", None, **def_)
d5 = decide("strike", "Cutter", **def_)
d6 = decide("strike", "Ketil", **def_)
d7 = decide("abandon", None, **def_)
d8 = decide("begin_plot", "the lord", **dict(def_, plot_choices=("recruit",),
                                              plot=None))
check("PL11 _decide_llm: a recruit at an offered name keeps its target; at a "
      "name not offered, or a verb not offered, it broods",
      d1["intent"] == "recruit" and d1["target"]["cid"] == "r1"
      and d2["intent"] == "brood" and d3["intent"] == "brood"
      and d8["intent"] == "brood", str([d["intent"] for d in (d1, d2, d3, d8)]))
check("PL12 'strike' is the plot's where strike_plot is offered and no crime "
      "mark is named (or the plot's target); a named crime mark stays the "
      "crime; 'abandon' reaches abandon_plot",
      d4["intent"] == "strike_plot" and d6["intent"] == "strike_plot"
      and d5["intent"] == "strike" and d7["intent"] == "abandon_plot",
      str([d["intent"] for d in (d4, d5, d6, d7)]))
d9 = decide("begin_plot", "the lord", plot=None, plot_choices=("begin_plot",),
            plot_targets=PL_TARGETS)
check("PL13 begin_plot at 'the lord' resolves to the offered lord entry",
      d9["intent"] == "begin_plot" and d9["target"].get("is_player")
      and d9["target"]["cid"] == "t1", str(d9))

# ----------------------------------------------------------------------------
# P - the person line, the faith, and the literal None
# ----------------------------------------------------------------------------
print("\n--- P: the person line ---")


def line_of(p, where="beside"):
    pls = {"beside": [], "elsewhere": [], "more_beside": 0,
           "more_elsewhere": 0}
    pls[where] = [p]
    t = out_of(ctx(people_lines=pls))
    head = "THE PEOPLE BESIDE YOU" if where == "beside" \
        else "ELSEWHERE WITHIN REACH"
    return sections(t).get(head, "")


KIN = [{"kind": "kin", "word": "son"}]
cases = {}
for label, ties in (("kin", KIN), ("other", [])):
    for word in ("interested", "very attracted", "deeply infatuated",
                 "neutral", None, "uninterested", "repulsed"):
        cases[(label, word)] = line_of(person(
            "Cynewulf Carter", ties=ties, feel=feel(at=word)))
check("P1 desire is told for every non-kin soul she knows in every band - "
      "an axis with nothing marked reads 'neutral'",
      all(("desire: " + (w or "neutral")) in cases[("other", w)]
          for w in ("interested", "very attracted", "deeply infatuated",
                    "neutral", None, "uninterested", "repulsed")),
      str({w: cases[("other", w)][-90:]
           for w in ("interested", "very attracted", "deeply infatuated",
                     "neutral", None, "uninterested", "repulsed")
           if ("desire: " + (w or "neutral")) not in cases[("other", w)]}))
check("P2 ...an adult immediate-kin line uses nuanced wording for positive "
      "attraction (aesthetic for interested; conflicted pull + cue for high)",
      "attraction: appreciates their looks" in cases[("kin", "interested")]
      and "desire: interested" not in cases[("kin", "interested")]
      and "attraction: conflicted pull" in cases[("kin", "very attracted")]
      and "tempts you" in cases[("kin", "very attracted")]
      and "desire: very attracted" not in cases[("kin", "very attracted")]
      and "desire: neutral" in cases[("kin", "neutral")])
stranger = person(name=None, shown="a tall woman in grey",
                  stranger=True, ties=[], station=None, rank_rel=None,
                  age_word="about thirty", feel=feel(None, at="very attracted"),
                  their_regard=None)
sl = line_of(stranger)
check("P3 a stranger shows no desire - his feelings are unknown, not "
      "neutral - and nothing of theirs for her",
      "a tall woman in grey" in sl and "desire" not in sl
      and "their desire" not in sl, sl)
rg = {}
for word in ("neutral", None, "very attracted"):
    rg[word] = line_of(person(
        "Gwladys Carter", their_regard={"opinion": "slightly friendly",
                                        "trust": None, "fear": None,
                                        "attraction": word}))
check("P4 what they feel for HER is said when it has formed ('their desire "
      "for you: <word>'), and never guessed when it has not (None: no "
      "feeling, no read)",
      all((("their desire for you: " + w) in rg[w]) if w
          else ("their desire for you" not in rg[w]) for w in rg),
      str(rg))
kl = line_of(lord(ties=[{"kind": "lord", "word": "your lord"},
                        {"kind": "kin", "word": "son"}]), "elsewhere")
check("P5 the lord's kin tie rides his line ('son'), and 'your lord' is "
      "not printed as a tie (his station says it)",
      "the lord" in kl and "son" in kl and "your lord" not in kl, kl)

beyond = person("Eadgyth of Wick", in_keep=False, seekable=False,
                ties=[{"kind": "kin", "word": "sister"}])
inside = person("Alan Sawyer", in_keep=True)
tb = out_of(ctx(people_lines={"beside": [], "elsewhere": [inside, beyond,
                                                          lord()],
                              "more_beside": 0, "more_elsewhere": 0}))
sb = sections(tb)
check("P6 a person with in_keep False never appears under ELSEWHERE IN THE "
      "KEEP (she is told apart, out of reach); one who lives in the keep "
      "and the lord away do",
      "Eadgyth of Wick" not in sb["ELSEWHERE WITHIN REACH"]
      and "Alan Sawyer" in sb["ELSEWHERE WITHIN REACH"]
      and "Ketil" in sb["ELSEWHERE WITHIN REACH"]
      and "Eadgyth of Wick" in sb.get("AWAY AND FAR", ""), str(list(sb)))

# the faith in its own words
words_c = rc.moral_words("rel_catholic")
words_s = rc.moral_words("rel_sunni")
fm_c = {"id": "rel_catholic", "name": "Catholicism", "sins": ["theft"],
        "virtues": ["charity"], "not_sins": None}
fm_s = {"id": "rel_sunni", "name": "Sunni Islam", "sins": ["usury"],
        "virtues": ["almsgiving"], "not_sins": None}
who_c = sections(out_of(ctx(faith_moral=fm_c)))["WHO YOU ARE"]
who_s = sections(out_of(ctx(faith_moral=fm_s)))["WHO YOU ARE"]
check("P7 the faith speaks in its own words (religion_catalog.moral_words, "
      "shared with the dialogue): a Christian and a Sunni soul are not told "
      "their wrongs under the same heading",
      words_c["wrongs"] != words_s["wrongs"]
      and f"{words_c['wrongs']}: theft" in who_c
      and f"{words_s['wrongs']}: usury" in who_s
      and words_c["virtues"] in who_c and words_s["virtues"] in who_s,
      who_c[-160:] + " | " + who_s[-160:])

# the literal None
loaded = ctx(
    age=None, sex=None, role=None, clock={"hhmm": None, "phase": None,
                                          "hour": None},
    next_meal={"meal": "supper", "hour": 17, "room_name": None},
    council_upcoming={"hour": 15, "room_name": None, "matter": None},
    shift_end_hour=None, room_owner={"own": False, "owners": []},
    posture=None, personality=None, values=None, faith_moral={
        "id": "rel_catholic", "name": "Catholicism", "sins": [],
        "virtues": [], "not_sins": None, "secret_name": None},
    secret=None, wound=None, never_would=None, current_mood=None,
    scheme={"kind": "feud", "target": None, "days_since": None,
            "next_beat": None},
    courtship={"with": "Sarra", "role": "courtee", "affair": False,
               "dates_so_far": None},
    people_lines={"beside": [
        person(name=None, shown="a stranger", stranger=True, ties=[],
               station=None, rank_rel=None, age_word=None, sex=None,
               their_regard=None, recollection=None, activity=None,
               posture=None),
        person("Sigrun Mason", age_word=None, sex=None, station=None,
               rank_rel=None, their_regard=None, married_to=None,
               activity=None, posture=None, feel=feel(None, None, None, None)),
        lord(known=[None, "He is fair."])],
        "elsewhere": [person("Alan Sawyer", station=None, rank_rel=None,
                             feel=feel(None))],
        "more_beside": 0, "more_elsewhere": 0},
    away_lines=[{"name": "Gilbert Turner", "station": None, "tie": None,
                 "back_in": None}],
    far_lines=[{"name": "Eadgyth of Wick", "station": None, "tie": None}],
    note_from_earlier=None, memories_recent=[{"text": "A thing.", "count": 1}],
    memories_older=[{"text": "Another.", "dated": None}], news=[None],
    reach_rows=[{"name": "Great Hall", "kind": "x", "hint": None}],
    word_line=None, refused_line=None, stranger_nudge=None)
tl = out_of(loaded)
check("P8 the literal 'None' never reaches the model, however much of the "
      "ctx is empty", not re.search(r"\bNone\b", tl),
      next((l for l in tl.splitlines() if "None" in l), ""))
check("P8b ...nor an unfilled placeholder or a Python repr",
      not re.search(r"\{[a-z_]+\}|\[\]|\{\}|<[a-z ]+ object", tl), tl[:300])
check("P8c ...in an empty ctx, a physician, a vampire or a child's message "
      "either", all(not re.search(r"\bNone\b", out_of(c, phys=bool(
          c.get("physician")))) for c in [ctx(), ctx(age=None),
                                          ctx(is_vampire=True),
                                          ctx(age=5), {}]))

# ----------------------------------------------------------------------------
# M - the menu and the engine agree
# ----------------------------------------------------------------------------
print("\n--- M: the menu and the engine ---")
static_menu = set(re.findall(r"(?m)^- ([a-z_]+):", ie.IDLE_STATIC_RULES))
enum_m = re.search(r"<one of: ([^>]*?) — or", ie.IDLE_STATIC_SCHEMA)
enum_names = ({x.strip() for x in enum_m.group(1).split("|")}
              if enum_m else set())
tail_names = set()
for c in (ctx(age=30, scheme=scheme, is_vampire=True,
              physician={"cid": "dr", "name": "Wystan Leech"}),
          ctx(age=30, grudge={"cid": "g", "name": "X"}),
          # The wrongs (C2b) are per-soul choices too: offered only when the
          # snapshot found the opening and the nature (ctx["crime_choices"]).
          ctx(age=30, crime_choices=["steal", "strike", "pick_lock"]),
          # The seek-trail choices (2026-10-12) are per-soul too: at a fresh
          # unanswered door, and with a bribee beside her and coin in hand.
          ctx(age=30, door_offer={"room_name": "Solar",
                                  "choices": ["enter_uninvited",
                                              "listen_at_door"]},
              bribe_offer={"choices": ["bribe"],
                           "bribee": {"cid": "b", "name": "Osric"},
                           "matter": "the theft"},
              # The Word (W3, 2026-10-26): per-soul gossip offer in _tail.
              gossip_offers=[{"listener_cid": "b", "listener_name": "Osric",
                              "deed_id": "d1", "line": "Edith wept"}],
              # Conversion V4b: the preacher's per-soul offer in _tail.
              preach_offers=[{"listener_cid": "b", "listener_name": "Osric",
                              "faith_name": "Catholicism"}],
              # CASES C5g-2b: the tale choices (invent_tale / bring_tale), offered per soul in _tail
              # from the offers' own data (rumours.TALE_CHOICE_TEXT / BRING_CHOICE_TEXT).
              tale_offers=[{"target_cid": "t2", "target_name": "Hild", "kind": "theft",
                            "deed_kind": "theft", "facts": [], "partner_cid": "",
                            "deed_words": "took what was not theirs", "motive": "grudge",
                            "motive_words": "your grudge"}],
              bring_offers=[{"target_cid": "t2", "target_name": "Hild", "deed_id": "d2",
                             "matter": "the theft", "motive": "grudge",
                             "motive_words": "your grudge"}],
              # CASES C7c: the case attempt (pry for what he knows / buy a sworn word), offered per soul
              # in _tail from case_attempts.CASE_*_CHOICE_TEXT.
              case_attempt_offers=[{"target_cid": "t3", "target_name": "Osric", "kind": "info",
                                    "ctype": "persuade", "how": "press", "case_id": "case_x",
                                    "matter": "the theft", "accused": "Hild",
                                    "motive": "your fear of judgement", "key": "k"}],
              # Visits P4: a guest's two asks of the lord, offered per soul in _tail.
              visit_asks=[{"intent": "ask_to_stay_longer", "listener_name": "the lord",
                           "days_left": 2, "hosted_days": 3},
                          {"intent": "ask_leave_early", "listener_name": "the lord",
                           "days_left": 2, "hosted_days": 3}]),
          # The plot (C2): per-soul too, offered only with its gate and the
          # people it may name (ctx["plot_choices"], ["plot_targets"]).
          ctx(age=30, plot_choices=("begin_plot",), plot_targets=PL_TARGETS),
          ctx(age=30, plot=PLOT, plot_targets=PL_TARGETS,
              plot_choices=("recruit", "seek_support", "strike_plot",
                            "abandon_plot")),
          # C8: the depose / betray verbs ride the same lane.
          ctx(age=30, plot_choices=("begin_depose_plot", "sell_secret_letter",
                                    "open_siege_gate"),
              plot_targets={
                  "begin_depose_plot": [{"cid": "t1", "shown": "the lord",
                                         "is_player": True,
                                         "claimant_shown": "Edda"}],
                  "sell_secret_letter": [{"cid": "b1", "shown": "Lord Hale",
                                          "victim_shown": "the lord"}],
                  "open_siege_gate": [{"cid": "t1", "shown": "the lord",
                                       "victim_shown": "the lord"}]}),
          ctx(age=30, plot={**PLOT, "kind": "depose", "is_ripe": True,
                            "claimant_shown": "Edda"},
              plot_choices=("strike_depose",)),
          # LIVING TOWNS: the road home, offered to a company member in a town
          # whose body has gone hard (ctx["town_leave"]).
          ctx(age=30, town_leave={"home": "Stagcross Castle"}),
          # S1a-B (2026-12-07): besieged sally-port flight offered in the tail
          # when ctx["sally_flight"] is set (inside FURTHER CHOICES FOR YOU).
          ctx(age=30, sally_flight={"band": "real", "ration_tier": "half",
                                    "larder_empty": False, "kin": False}),
          ctx(age=14)):
    tail_names |= offered(out_of(c))
ALL_OFFERED = static_menu | enum_names | tail_names
bad = sorted(n for n in ALL_OFFERED
             if not (n in ie.INTENTS or ie._INTENT_ALIASES.get(n) in ie.INTENTS))
check("M1 every intent offered anywhere - the static menu, the schema's "
      "enum, the tail - is an INTENT or an alias that maps into INTENTS "
      "(an unlisted one is demoted to brood before _execute sees it)",
      not bad and static_menu and enum_names and tail_names,
      f"bad={bad} menu={len(static_menu)} enum={len(enum_names)} "
      f"tail={len(tail_names)}")
check("M2 the schema's enum is a subset of the static menu (the menu "
      "describes each choice once, the enum only names it)",
      enum_names <= static_menu, str(sorted(enum_names - static_menu)))
check("M3 the per-soul choices are in the tail only: none is in the static "
      "menu or enum",
      not (tail_names & (static_menu | enum_names)),
      str(sorted(tail_names & (static_menu | enum_names))))
# Internal intents other lanes use (never chosen by the decide call).
EXEMPT = {"witness_react", "door_react", "summons_react"}
# CONVERSION V4b: `proselytise` is offered only once Opus writes faith_spread.PROSELYTISE_CHOICE_TEXT (an empty
# PROMPT placeholder: no model is shown it). The exemption lapses the day the text is written.
from db import faith_spread as _fs_m4
PENDING_TEXT = set() if (_fs_m4.PROSELYTISE_CHOICE_TEXT or "").strip() else {"proselytise"}
# THE STAY (visits epic P4): the guest's two asks of the lord, offered only once Opus writes
# visits.ASK_STAY_CHOICE_TEXT / ASK_LEAVE_CHOICE_TEXT (EMPTY placeholders). Each exemption lapses with its text.
from db import visits as _vs_m4
if not (_vs_m4.ASK_STAY_CHOICE_TEXT or "").strip():
    PENDING_TEXT.add("ask_to_stay_longer")
if not (_vs_m4.ASK_LEAVE_CHOICE_TEXT or "").strip():
    PENDING_TEXT.add("ask_leave_early")
reached = ALL_OFFERED | {ie._INTENT_ALIASES[n] for n in ALL_OFFERED
                         if n in ie._INTENT_ALIASES}
missing = sorted(i for i in ie.INTENTS if i not in reached and i not in EXEMPT
                 and i not in PENDING_TEXT)
check("M4 every intent a soul can choose by the decide call is offered "
      "somewhere - the static text or the tail (advance_plot as "
      "press_scheme); nothing in INTENTS is left unoffered",
      not missing and not (EXEMPT & set(ie.INTENTS)), str(missing))
check("M5 no alias is the name of a real intent (the rest -> unwind trap)",
      all(k not in ie.INTENTS for k in ie._INTENT_ALIASES))

# --- R: a read of someone else's heart (feel_words.read_of) --------------------
from db import feel_words as _fw_r
_reads1 = [_fw_r.read_of(30, 1, f"a|b|d|op{i}") for i in range(200)]
_reads2 = [_fw_r.read_of(30, 2, f"a|b|d|op{i}") for i in range(200)]
check("R1 a read always holds the truth inside its range",
      all(lo <= 30 <= hi for _, lo, hi in _reads1 + _reads2))
check("R2 an acquaintance's read wanders wide, the inner circle's stays close",
      max(abs(r - 30) for r, _, _ in _reads1) > 25
      and max(abs(r - 30) for r, _, _ in _reads2) <= _fw_r.READ_SPREAD[2])
check("R3 a read is steady for the same seed (one day, one pair, one axis)",
      _fw_r.read_of(30, 1, "x|y|d|op") == _fw_r.read_of(30, 1, "x|y|d|op"))
check("R5 no feeling, no read: a feeling never formed (0) is not rolled",
      _fw_r.read_of(0, 1, "a|b|d|op") is None
      and _fw_r.read_of(None, 2, "a|b|d|op") is None)
check("R6 a soul with nothing formed toward you reads as nothing to read",
      "nothing you can read in them yet" in ir._person(
          {"name": "A", "ties": [], "feel": {"opinion": "warm"},
           "their_regard": {"opinion": None, "trust": None, "fear": None,
                            "attraction": None, "tier": 1}}, False))
check("R4 the rendered read says it is a read and may be wrong",
      "which may be wrong" in ir._person(
          {"name": "A", "ties": [], "feel": {"opinion": "warm"},
           "their_regard": {"opinion": "slightly cool", "tier": 1}}, False))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
