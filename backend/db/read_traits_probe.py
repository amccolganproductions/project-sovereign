"""
Read-traits probe - a read of someone else's heart weighs the TRAITS of both
souls (user, 2026-10-06: "reading people should weigh in their traits").

`feel_words.read_of(val, tier, seed, axis, reader_traits, other_traits)` rolls
a read within a spread by familiarity tier. The traits of the one being read
(how much they show) and of the reader (how well they read) scale that spread,
and a few traits shift the read itself - the mask of a Deceitful soul, a
Paranoid or Trusting reader's temper - so a soul can be FOOLED: the truth may
lie outside the range shown. The dialogue (`main._perceived_rel`) and the idle
snapshot (`snapshot_facts._their_regard`) both call it.

This probe is PURE: no world, no database, no model. It pins, over many seeds:

  T  THE TABLES: the traits that hide make the spread wider, the ones that
     show make it narrower, a better reader narrows it and a worse one widens
     it; the table keys the design names are all there.
  S  THE SPREAD: the range's half-width is the tier's spread times every
     applicable multiplier, clamped to 5..70; Lustful narrows ATTRACTION only;
     an Honest soul reads tighter than a Deceitful one (mean |read - truth|),
     a Genius closer than an Imbecile.
  M  THE MASK: a Deceitful soul's negative opinion or trust reads WARMER than
     an Honest soul's, a Trusting reader warmer still, a Paranoid reader
     cooler; the mask touches neither fear nor attraction nor a positive
     feeling; a fooled reader's range may exclude the truth, and nobody else's
     ever does.
  B  THE TEMPER: a Paranoid reader's opinion and trust read cooler, a Trusting
     reader's warmer, and neither moves fear or attraction.
  C  THE CLAMPS: reads and ranges stay inside -100..100 whatever stacks.
  N  THE OLD DOOR: a call with no traits (or traits that weigh nothing) is
     byte-identical to the familiarity-only read of before; 0 / None still
     read None; the same seed always rolls the same read.
  D  DESCRIBED STRINGS: "Lustful (You are ...)" matches by its leading word,
     and a description that merely contains a trait's word, or a trait that
     merely ends in another's name (Unintelligent), never answers for it.
  W  THE WIRING: the idle snapshot's `_their_regard` and the dialogue's
     `_perceived_rel` (lifted from main.py by ast; main is never imported)
     carry both souls' traits and the axis into the read.

Run through the runner (no world is needed, but it hands one anyway):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe read_traits_probe
"""
import ast
import os
import sys
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import feel_words as fw                    # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    msg = name + (f" ({detail})" if detail and not cond else "")
    (PASSED if cond else FAILED).append(msg)
    print(("PASS " if cond else "FAIL ") + msg)


N = 600                      # seeds per statistical check
AXES = ("opinion", "trust", "fear", "attraction")


def reads(val, tier, axis, reader=(), other=(), n=N, tag="x"):
    return [fw.read_of(val, tier, f"{tag}|{i}", axis, reader, other)
            for i in range(n)]


def mean(xs):
    xs = list(xs)
    return sum(xs) / len(xs)


def mean_read(val, tier, axis, reader=(), other=()):
    return mean(r for r, _, _ in reads(val, tier, axis, reader, other))


def mean_err(val, tier, axis, reader=(), other=()):
    return mean(abs(r - val) for r, _, _ in reads(val, tier, axis, reader,
                                                  other))


def spread_seen(tier, axis, reader=(), other=()):
    """The half-width of a read as the RANGE shows it: found on a seed whose
    range is clipped by neither end, where hi - lo is exactly 2 * spread."""
    for i in range(400):
        r, lo, hi = fw.read_of(1, tier, f"sp|{i}", axis, reader, other)
        if lo > -100 and hi < 100:
            return (hi - lo) / 2
    return None


def expected_spread(tier, mult):
    return max(fw.READ_SPREAD_MIN,
               min(fw.READ_SPREAD_MAX, int(round(fw.READ_SPREAD[tier] * mult))))


# --- T: the tables -----------------------------------------------------------
check("T1 the design's traits are all in the tables: Deceitful, Shy, Calm, "
      "Honest, Wrathful, Gregarious, Impatient for the one read; Lustful on "
      "attraction; Genius, Intelligent, Unintelligent, Imbecile, Lunatic for "
      "the reader; Paranoid and Trusting for the temper",
      {"Deceitful", "Shy", "Calm", "Honest", "Wrathful", "Gregarious",
       "Impatient"} <= set(fw.READ_SHOWN_BY_OTHER)
      and "Lustful" in fw.READ_SHOWN_BY_OTHER_AXIS.get("attraction", {})
      and {"Genius", "Intelligent", "Unintelligent", "Imbecile",
           "Lunatic"} <= set(fw.READ_SKILL_OF_READER)
      and {"Paranoid", "Trusting"} <= set(fw.READ_BIAS_OF_READER))
check("T2 what hides is wider and what shows is tighter, a better reader "
      "tighter and a worse one wider",
      all(fw.READ_SHOWN_BY_OTHER[t] > 1 for t in ("Deceitful", "Shy", "Calm"))
      and all(fw.READ_SHOWN_BY_OTHER[t] < 1
              for t in ("Honest", "Wrathful", "Gregarious", "Impatient"))
      and fw.READ_SHOWN_BY_OTHER_AXIS["attraction"]["Lustful"] < 1
      and all(fw.READ_SKILL_OF_READER[t] < 1 for t in ("Genius",
                                                       "Intelligent"))
      and all(fw.READ_SKILL_OF_READER[t] > 1
              for t in ("Unintelligent", "Imbecile", "Lunatic"))
      and fw.READ_SKILL_OF_READER["Genius"]
      < fw.READ_SKILL_OF_READER["Intelligent"]
      and fw.READ_SKILL_OF_READER["Unintelligent"]
      < fw.READ_SKILL_OF_READER["Imbecile"])
check("T3 the spread band is 5..70",
      (fw.READ_SPREAD_MIN, fw.READ_SPREAD_MAX) == (5, 70))

# --- S: the spread -----------------------------------------------------------
check("S1 every trait of the one read sets the range's half-width to the "
      "tier's spread times its multiplier, at each tier",
      all(spread_seen(t, "opinion", (), (tr,))
          == expected_spread(t, fw.READ_SHOWN_BY_OTHER[tr])
          for t in (1, 2) for tr in fw.READ_SHOWN_BY_OTHER),
      str({tr: (spread_seen(1, "opinion", (), (tr,)),
                expected_spread(1, fw.READ_SHOWN_BY_OTHER[tr]))
           for tr in fw.READ_SHOWN_BY_OTHER}))
check("S2 every trait of the reader does the same",
      all(spread_seen(t, "opinion", (tr,), ())
          == expected_spread(t, fw.READ_SKILL_OF_READER[tr])
          for t in (1, 2) for tr in fw.READ_SKILL_OF_READER),
      str({tr: (spread_seen(1, "opinion", (tr,), ()),
                expected_spread(1, fw.READ_SKILL_OF_READER[tr]))
           for tr in fw.READ_SKILL_OF_READER}))
_two = ("Deceitful", "Shy")
check("S3 the multipliers stack: a Deceitful and Shy soul read by an Imbecile",
      spread_seen(1, "opinion", ("Imbecile",), _two)
      == expected_spread(1, fw.READ_SHOWN_BY_OTHER["Deceitful"]
                         * fw.READ_SHOWN_BY_OTHER["Shy"]
                         * fw.READ_SKILL_OF_READER["Imbecile"]))
check("S4 the spread is clamped to 5..70: an Honest soul read by a Genius at "
      "the inner circle's 12 bottoms out at 5, and everything piled on a "
      "stranger's 50 tops out at 70",
      spread_seen(2, "opinion", ("Genius",), ("Honest", "Gregarious")) == 5
      and spread_seen(0, "opinion", ("Imbecile", "Lunatic"),
                      ("Deceitful", "Shy", "Calm")) == 70)
check("S5 Lustful narrows ATTRACTION only: opinion, trust and fear keep the "
      "tier's spread",
      spread_seen(1, "attraction", (), ("Lustful",))
      == expected_spread(1, fw.READ_SHOWN_BY_OTHER_AXIS["attraction"]
                         ["Lustful"])
      and all(spread_seen(1, ax, (), ("Lustful",)) == fw.READ_SPREAD[1]
              for ax in ("opinion", "trust", "fear")))
check("S6 with no axis named, an axis-only trait weighs nothing",
      spread_seen(1, None, (), ("Lustful",)) == fw.READ_SPREAD[1])
check("S7 read_spread says the same as the range does",
      all(fw.read_spread(t, "opinion", ("Imbecile",), ("Deceitful",))
          == spread_seen(t, "opinion", ("Imbecile",), ("Deceitful",))
          for t in (0, 1, 2)))

_e_plain = mean_err(30, 1, "opinion")
_e_honest = mean_err(30, 1, "opinion", (), ("Honest",))
_e_decei = mean_err(30, 1, "opinion", (), ("Deceitful",))
check("S8 an Honest soul reads tighter than a Deceitful one, and tighter than "
      "an unmarked one (mean |read - truth| over %d seeds)" % N,
      _e_honest < _e_plain < _e_decei,
      f"honest {_e_honest:.1f} plain {_e_plain:.1f} deceitful {_e_decei:.1f}")
_e_gen = mean_err(30, 1, "opinion", ("Genius",))
_e_imb = mean_err(30, 1, "opinion", ("Imbecile",))
check("S9 a Genius reads closer than an Imbecile, and closer than a reader "
      "with no mark",
      _e_gen < _e_plain < _e_imb,
      f"genius {_e_gen:.1f} plain {_e_plain:.1f} imbecile {_e_imb:.1f}")
_e_lu = mean_err(30, 1, "attraction", (), ("Lustful",))
_e_la = mean_err(30, 1, "attraction")
_e_lo = mean_err(30, 1, "opinion", (), ("Lustful",))
_e_lp = mean_err(30, 1, "opinion")
check("S10 a Lustful soul's attraction reads tighter, their opinion no "
      "tighter than anyone's",
      _e_lu < _e_la and abs(_e_lo - _e_lp) < 0.5,
      f"attr {_e_lu:.1f} vs {_e_la:.1f}; opinion {_e_lo:.1f} vs {_e_lp:.1f}")

# --- M: the mask -------------------------------------------------------------
_h = mean_read(-40, 1, "opinion", (), ("Honest",))
_d = mean_read(-40, 1, "opinion", (), ("Deceitful",))
_dt = mean_read(-40, 1, "opinion", ("Trusting",), ("Deceitful",))
_dp = mean_read(-40, 1, "opinion", ("Paranoid",), ("Deceitful",))
check("M1 a Deceitful soul's -40 opinion reads warmer on average than an "
      "Honest soul's -40, around -20 as the design says",
      _d > _h + 10 and -28 <= _d <= -12 and -46 <= _h <= -34,
      f"honest {_h:.1f} deceitful {_d:.1f}")
check("M2 a Trusting reader is fooled more: warmer still than the "
      "unmarked reader; a Paranoid reader is cooler than the unmarked one, "
      "and cooler than an honest soul reads to anyone",
      _dt > _d + 5 and _dp < _d - 15 and _dp < _h,
      f"trusting {_dt:.1f} plain {_d:.1f} paranoid {_dp:.1f}")
_dt_trust = mean_read(-40, 1, "trust", (), ("Deceitful",))
_dt_ht = mean_read(-40, 1, "trust", (), ("Honest",))
check("M3 the mask works on trust as it does on opinion",
      _dt_trust > _dt_ht + 10, f"{_dt_trust:.1f} vs {_dt_ht:.1f}")
check("M4 the mask touches neither fear nor attraction, and nothing that is "
      "warm already",
      all(abs(mean_read(-40, 1, ax, (), ("Deceitful",))
              - mean_read(-40, 1, ax, (), ("Honest",))) < 4
          for ax in ("fear", "attraction"))
      and abs(mean_read(40, 1, "opinion", (), ("Deceitful",))
              - mean_read(40, 1, "opinion", (), ("Honest",))) < 4)
_ex_none = sum(1 for r, lo, hi in reads(-40, 2, "opinion")
               if not lo <= -40 <= hi)
_ex_mask = sum(1 for r, lo, hi in reads(-40, 2, "opinion", ("Trusting",),
                                        ("Deceitful",))
               if not lo <= -40 <= hi)
_ex_plain = sum(1 for r, lo, hi in reads(-40, 2, "opinion", (), ("Honest",))
                if not lo <= -40 <= hi)
check("M5 a fooled reader's range can exclude the truth (mostly, at the inner "
      "circle's tight spread); an unfooled read's range never does",
      _ex_mask > N // 2 and _ex_none == 0 and _ex_plain == 0,
      f"fooled {_ex_mask}/{N}, plain {_ex_none}, honest {_ex_plain}")
check("M6 the mask alone (an unmarked reader) can leave the truth outside "
      "the range too, at the inner circle's spread",
      sum(1 for r, lo, hi in reads(-40, 2, "opinion", (), ("Deceitful",))
          if not lo <= -40 <= hi) > 0)

# --- B: the temper -----------------------------------------------------------
_p0 = mean_read(30, 1, "opinion")
_pp = mean_read(30, 1, "opinion", ("Paranoid",))
_pt = mean_read(30, 1, "opinion", ("Trusting",))
check("B1 a Paranoid reader's opinion reads cooler by the table's points, a "
      "Trusting reader's warmer",
      abs((_pp - _p0) - fw.READ_BIAS_OF_READER["Paranoid"]["opinion"]) < 2.5
      and abs((_pt - _p0) - fw.READ_BIAS_OF_READER["Trusting"]["opinion"])
      < 2.5,
      f"plain {_p0:.1f} paranoid {_pp:.1f} trusting {_pt:.1f}")
_tp = mean_read(30, 1, "trust", ("Paranoid",)) - mean_read(30, 1, "trust")
_tt = mean_read(30, 1, "trust", ("Trusting",)) - mean_read(30, 1, "trust")
check("B2 and so does their trust read",
      abs(_tp - fw.READ_BIAS_OF_READER["Paranoid"]["trust"]) < 2.5
      and abs(_tt - fw.READ_BIAS_OF_READER["Trusting"]["trust"]) < 2.5,
      f"paranoid {_tp:.1f} trusting {_tt:.1f}")
check("B3 neither moves a fear read or an attraction read",
      all(abs(mean_read(30, 1, ax, (tr,)) - mean_read(30, 1, ax)) < 2.5
          for ax in ("fear", "attraction") for tr in ("Paranoid", "Trusting")))

# --- C: the clamps -----------------------------------------------------------
_wild = []
for v in (-100, -73, -5, 5, 61, 100):
    for ax in AXES:
        for t in (0, 1, 2):
            _wild += reads(v, t, ax, ("Imbecile", "Trusting"),
                           ("Deceitful", "Shy", "Calm"), n=60)
            _wild += reads(v, t, ax, ("Paranoid", "Genius"), ("Honest",), n=60)
check("C1 reads and ranges stay inside -100..100 whatever stacks, and a range "
      "never inverts",
      all(-100 <= r <= 100 and -100 <= lo <= r <= hi <= 100
          for r, lo, hi in _wild),
      str(next(((r, lo, hi) for r, lo, hi in _wild
                if not (-100 <= r <= 100 and -100 <= lo <= r <= hi <= 100)),
               None)))

# --- N: the old door ---------------------------------------------------------


def _old_read_of(val, tier, seed):
    """The familiarity-only read as it stood before the traits (a verbatim
    copy: the reference the old door must still equal)."""
    try:
        v = int(round(val if val is not None else 0))
    except (TypeError, ValueError):
        v = 0
    if v == 0:
        return None
    spread = fw.READ_SPREAD.get(max(0, min(2, int(tier or 0))), 40)
    h = (zlib.crc32(str(seed).encode("utf-8")) & 0xFFFFFFFF) / 2 ** 32
    r = max(-100, min(100, v + int(round((2 * h - 1) * spread))))
    return r, max(-100, r - spread), min(100, r + spread)


_old_same = _axis_same = _inert_same = True
_n_cmp = 0
for v in (-100, -73, -40, -9, -1, 1, 30, 77, 100, None, 0, "12", 2.6):
    for t in (0, 1, 2, None, 5, -1):
        for i in range(25):
            s = f"a|b|d|{i}"
            ref = _old_read_of(v, t, s)
            _n_cmp += 1
            if fw.read_of(v, t, s) != ref:
                _old_same = False
            if any(fw.read_of(v, t, s, ax) != ref for ax in AXES + (None,)):
                _axis_same = False
            if (fw.read_of(v, t, s, "opinion", None, None) != ref
                    or fw.read_of(v, t, s, "opinion", [], []) != ref
                    or fw.read_of(v, t, s, "trust", ("Brave", "Humble"),
                                  ("Generous", "Diligent")) != ref
                    or fw.read_of(v, t, s, "attraction",
                                  ["Chaste (You keep to ...)"],
                                  {"Content"}) != ref):
                _inert_same = False
check("N1 an old-signature call is identical to the familiarity-only read of "
      "before (%d value/tier/seed triples)" % _n_cmp, _old_same)
check("N2 naming an axis alone changes nothing", _axis_same)
check("N3 no traits, None, or traits that weigh nothing change nothing",
      _inert_same)
check("N4 no feeling, no read: 0 and None read None whatever the traits",
      fw.read_of(0, 1, "a|b|d|op", "opinion", ("Imbecile",),
                 ("Deceitful",)) is None
      and fw.read_of(None, 2, "a|b|d|op", "trust", ("Paranoid",),
                     ("Deceitful",)) is None
      and fw.read_of(0, 0, "a|b|d|op") is None)
check("N5 the same seed rolls the same read, traits and all, and a different "
      "seed a different one",
      fw.read_of(-40, 1, "x|y|d", "opinion", ("Paranoid",), ("Deceitful",))
      == fw.read_of(-40, 1, "x|y|d", "opinion", ("Paranoid",), ("Deceitful",))
      and len({fw.read_of(-40, 1, f"x|y|d{i}", "opinion", ("Paranoid",),
                          ("Deceitful",))[0] for i in range(40)}) > 10)
check("N6 the order the traits arrive in changes nothing",
      all(fw.read_of(-37, 1, f"o|{i}", "opinion",
                     ("Trusting", "Lunatic", "Genius"),
                     ("Shy", "Deceitful", "Honest", "Calm"))
          == fw.read_of(-37, 1, f"o|{i}", "opinion",
                        ["Genius", "Lunatic", "Trusting"],
                        {"Calm", "Honest", "Deceitful", "Shy"})
          for i in range(60)))

# --- D: described strings ----------------------------------------------------
_desc = "Lustful (You are given to the pleasures of the flesh.)"
check("D1 a described trait matches by its leading word, as the bare name does",
      spread_seen(1, "attraction", (), (_desc,))
      == spread_seen(1, "attraction", (), ("Lustful",))
      != fw.READ_SPREAD[1]
      and spread_seen(1, "opinion", ("Genius (You see through nearly "
                                     "everyone.)",), ())
      == spread_seen(1, "opinion", ("Genius",), ()) != fw.READ_SPREAD[1]
      and fw.read_of(-40, 1, "d|1", "opinion", ("Trusting (You think the "
                                                "best of people.)",),
                     ("Deceitful (You lie easily.)",))
      == fw.read_of(-40, 1, "d|1", "opinion", ("Trusting",), ("Deceitful",)))
check("D2 a description that merely contains a trait's word never answers "
      "for it",
      spread_seen(1, "attraction", (), ("Chaste (You keep far from anything "
                                        "Lustful.)",)) == fw.READ_SPREAD[1]
      and fw.read_of(-40, 1, "d|2", "opinion", (),
                     ("Honest (You never lie; a Deceitful friend grieves "
                      "you.)",))
      == fw.read_of(-40, 1, "d|2", "opinion", (), ("Honest",)))
check("D3 Unintelligent is not Intelligent, whatever follows it",
      spread_seen(1, "opinion", ("Unintelligent (Slow of wit.)",), ())
      == expected_spread(1, fw.READ_SKILL_OF_READER["Unintelligent"])
      and spread_seen(1, "opinion", ("Intelligent (Quick of wit.)",), ())
      == expected_spread(1, fw.READ_SKILL_OF_READER["Intelligent"]))
check("D4 a comma ends the leading word too, and a bare string is one trait",
      spread_seen(1, "opinion", ("Genius, though few know it",), ())
      == spread_seen(1, "opinion", "Genius", ())
      == expected_spread(1, fw.READ_SKILL_OF_READER["Genius"]))

# --- W: the wiring -----------------------------------------------------------
from db import snapshot_facts as sf               # noqa: E402


def _bulk(other_traits, val, cid="x"):
    b = sf.Bulk()
    b.chars[cid] = {"visible": list(other_traits)}
    b.from_me = {ax: {cid: val} for ax in AXES}
    return b


def _regard_centre(other_traits, val, reader=(), tier=1, n=300):
    cs = []
    for i in range(n):
        w = sf._their_regard(_bulk(other_traits, val), "x", tier,
                             f"me|x|d{i}", reader)
        lo, hi = w["opinion_range"]
        cs.append((lo + hi) / 2)
    return mean(cs)


_wh = _regard_centre(("Honest",), -40)
_wd = _regard_centre(("Deceitful",), -40)
_wdt = _regard_centre(("Deceitful",), -40, ("Trusting",))
_wdp = _regard_centre(("Deceitful",), -40, ("Paranoid",))
check("W1 the idle snapshot's _their_regard reads the other's visible traits "
      "from the batch and the reader's from the member: a Deceitful soul's "
      "-40 reads warmer than an Honest soul's, a Trusting reader's warmer "
      "still, a Paranoid reader's cooler",
      _wd > _wh + 8 and _wdt > _wd + 5 and _wdp < _wd - 15,
      f"honest {_wh:.1f} deceitful {_wd:.1f} trusting {_wdt:.1f} "
      f"paranoid {_wdp:.1f}")
_w0 = sf._their_regard(_bulk((), -40), "x", 1, "me|x|d1")
_w_old = fw.read_of(-40, 1, "me|x|d1|opinion")
_unlisted = sf.Bulk()                  # her edges exist, the character row does not
_unlisted.from_me = {ax: {"ghost": -40} for ax in AXES}
_wg = sf._their_regard(_unlisted, "ghost", 1, "me|x|d1")
check("W2 with no traits on either side _their_regard is the old read, and a "
      "soul missing from the character batch reads as unmarked, not as a "
      "crash",
      _w0["opinion_range"] == [_w_old[1], _w_old[2]]
      and _w0["opinion"] == fw.word("opinion", _w_old[0])
      and _wg["opinion_range"] == _w0["opinion_range"])
check("W3 an axis never formed is still None through the traits' door",
      sf._their_regard(_bulk(("Deceitful",), 0), "x", 1, "me|x|d1")
      ["opinion"] is None
      and sf._their_regard(_bulk(("Deceitful",), 0), "x", 1, "me|x|d1")
      ["opinion_range"] is None)

# the dialogue's _perceived_rel: lifted from main.py by ast (importing main
# boots a world), exec'd against the real feel_words.
_main_src = open(os.path.join(os.path.dirname(__file__), "..", "main.py"),
                 encoding="utf-8").read()
_tree = ast.parse(_main_src)
_fn_src = next(ast.get_source_segment(_main_src, n) for n in _tree.body
               if isinstance(n, ast.FunctionDef) and n.name == "_perceived_rel")
_ns = {"approx_opinion": fw.approx_opinion}
exec(_fn_src, _ns)
_pr = _ns["_perceived_rel"]


def _range_of(txt):
    # "roughly -34 to +6 (word)" -> (-34, 6)
    a = txt.split("roughly ")[1].split(" to ")
    return int(a[0]), int(a[1].split(" ")[0])


def _pr_centre(other, reader=(), n=300):
    cs = []
    for i in range(n):
        lo, hi = _range_of(_pr(-40, fw.approx_opinion, 1, f"s|o|d{i}|op",
                               "opinion", reader, other))
        cs.append((lo + hi) / 2)
    return mean(cs)


_ph, _pd = _pr_centre(("Honest",)), _pr_centre(("Deceitful",))
_pdt = _pr_centre(("Deceitful",), ("Trusting",))
_pdp = _pr_centre(("Deceitful",), ("Paranoid",))
check("W4 the dialogue's _perceived_rel takes the axis and both souls' traits: "
      "the same mask, the same fooled reader, the same sceptic",
      _pd > _ph + 8 and _pdt > _pd + 5 and _pdp < _pd - 15,
      f"honest {_ph:.1f} deceitful {_pd:.1f} trusting {_pdt:.1f} "
      f"paranoid {_pdp:.1f}")
_old_txt = _pr(-40, fw.approx_opinion, 1, "s|o|d1|op")
_o = _old_read_of(-40, 1, "s|o|d1|op")
check("W5 _perceived_rel with no traits says what it said before, and still "
      "answers 'nothing you can read in them yet' for a feeling not formed",
      _old_txt == f"roughly {_o[1]:+d} to {_o[2]:+d} "
                  f"({fw.approx_opinion(_o[0])})"
      and _pr(0, fw.approx_opinion, 1, "s|o|d1|op", "opinion", ("Imbecile",),
              ("Deceitful",)) == "nothing you can read in them yet")


class _Calls(ast.NodeVisitor):
    def __init__(self):
        self.calls = []

    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id == "_perceived_rel":
            self.calls.append(node)
        self.generic_visit(node)


_v = _Calls()
_v.visit(_tree)
_sites = [c for c in _v.calls
          if len(c.args) >= 5 and isinstance(c.args[4], ast.Constant)]
check("W6 every dialogue call site of _perceived_rel names its axis and "
      "passes both souls' traits - the four feelings, once each",
      len(_v.calls) == 4 and len(_sites) == 4
      and sorted(c.args[4].value for c in _sites) == sorted(AXES)
      and all(any(isinstance(a, ast.Starred) for a in c.args) for c in _sites),
      f"calls={len(_v.calls)} with an axis={len(_sites)}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
