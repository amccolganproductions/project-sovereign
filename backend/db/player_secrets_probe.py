"""The secrets the player CHOSE hold; loves the wizard asked for are dealt.

PLAN v2 of 2026-11-22 (user decisions D1-D5):

  * D1/D2 A two-way secret chosen for the ruler holds where the realm allows.
    When only sexuality blocks an INCESTUOUS pair, the single best-fitting
    kinsman is made Bisexual — at the commit, after the pick, never before —
    and recorded in realm.made_bisexual (the rule Against Nature already used).
  * D3 An unwed or widowed ruler's ADULTERER is a live affair with a soul
    married to a third soul; the pair is recorded by the adultery law and the
    affair is dated inside that marriage. With no married soul it is dropped.
  * D4 An NPC's Incestuous is made to fit the same way. Asexual souls never.
  * D5 Past loves: "lovers" gives the ruler a live lover (never kin, made to
    fit when nobody else will do); "none" gives him no live starting lover.
  * Where a MUTUAL candidate exists nobody is made to fit, so a world that
    dealt a pair before deals that same pair now.

Synthetic realms over the real passes: no world, no LLM, no graph. Run it
through the runner (run_probes.py --probe player_secrets_probe) or directly.
"""
import contextlib
import datetime
import io
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"\n       {detail}" if detail and not cond else ""))


from db import population_engine as pe  # noqa: E402


class _C:
    def __init__(self, cid, name, gender, **kw):
        self.id, self.name, self.gender = cid, name, gender
        self.hidden_traits = []
        self.visible_traits = []
        self.physical_traits = []
        self.age = 30
        self.gen_dead = False
        self.sexuality = "Heterosexual"
        self.attractions = {}
        self.opinions = {}
        self.is_noble = False
        for k, v in kw.items():
            setattr(self, k, v)


class _Realm:
    def __init__(self, ents, player=None):
        # every entry carries the keys the forge's own passes read
        self.characters = []
        for e in ents:
            if not isinstance(e, dict):
                e = {"char": e}
            e.setdefault("relation", None)
            e.setdefault("relative_to", None)
            e.setdefault("role", "Player" if (player is not None and e["char"] is player)
                         else "Courtier")
            self.characters.append(e)
        self.secret_pairs = []
        self.gen_met = set()
        self.player_bonds = []
        self.gen_met_extra = []


def _kin(parent_map, parents, *souls):
    for s in souls:
        parent_map.setdefault(s.id, []).extend(parents)


def _run(realm, pm, spouse_pairs=(), player_id=None, quiet=True):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = pe.assign_secret_partners(realm, pm, list(spouse_pairs),
                                        player_id=player_id)
    if not quiet:
        print(buf.getvalue())
    return out, buf.getvalue()


def _sp(c):
    return getattr(c, "secret_partner", None) or {}


# ---------------------------------------------------------------------------
print("\n--- 1: Eithne's family - a Homosexual woman, Heterosexual kin ---")


def _eithne():
    ei = _C("eithne", "Eithne", "Female", age=30, sexuality="Homosexual",
            hidden_traits=["Incestuous"])
    mo = _C("mother", "Mor", "Female", age=55)
    s1 = _C("sis1", "Aoife", "Female", age=28)
    s2 = _C("sis2", "Brigid", "Female", age=25)
    s3 = _C("sis3", "Ciara", "Female", age=22)
    fa = _C("father", "Fergus", "Male", age=60, gen_dead=True)
    pm = {}
    _kin(pm, ["father", "mother"], ei, s1, s2, s3)
    realm = _Realm([ei, mo, s1, s2, s3, fa], player=ei)
    return realm, pm, ei, [mo, s1, s2, s3]


_r1, _pm1, _ei, _kin1 = _eithne()
(_p1, _d1), _log1 = _run(_r1, _pm1, player_id=_ei.id)
_made = [k for k in _kin1 if k.sexuality == "Bisexual"]
check("Incestuous is KEPT on the ruler", "Incestuous" in _ei.hidden_traits,
      str((_p1, _d1)))
check("...a live pair, both sides pointing at each other",
      len(_p1) == 1 and _sp(_ei).get("id") in {k.id for k in _kin1}
      and _sp(next(k for k in _kin1 if k.id == _sp(_ei).get("id"))).get("id") == _ei.id,
      str(_p1))
check("...exactly one kinswoman made Bisexual, and she is the partner",
      len(_made) == 1 and _made[0].id == _sp(_ei).get("id"),
      str([(k.name, k.sexuality) for k in _kin1]))
check("...realm.made_bisexual lists her (and only her)",
      list(getattr(_r1, "made_bisexual", []) or []) == [_made[0].id] if _made else False,
      str(getattr(_r1, "made_bisexual", None)))
check("...the near-age sister, not the mother (the age gap still counts)",
      _sp(_ei).get("id") != "mother", str(_sp(_ei)))
check("...she holds Incestuous too", bool(_made) and "Incestuous" in _made[0].hidden_traits)

# ---------------------------------------------------------------------------
print("\n--- 2: widowed ruler + Adulterer, a married courtier ---")


def _widower(recent=False):
    lord = _C("lord", "Osric", "Male", age=40, hidden_traits=["Adulterer"])
    agnes = _C("agnes", "Agnes", "Female", age=32, dob=datetime.date(1033, 3, 1))
    hugh = _C("hugh", "Hugh", "Male", age=36, dob=datetime.date(1029, 5, 1))
    sis = _C("sis", "Edith", "Female", age=35)          # his married sister
    sis_h = _C("sish", "Wulf", "Male", age=38)
    maid = _C("maid", "Gytha", "Female", age=24)          # unwed: no candidate
    pm = {}
    _kin(pm, ["pf", "pm"], lord, sis)
    realm = _Realm([lord, agnes, hugh, sis, sis_h, maid], player=lord)
    spouses = [("agnes", "hugh"), ("hugh", "agnes"), ("sis", "sish"), ("sish", "sis")]
    return realm, pm, spouses, lord, agnes, sis, maid


_r2, _pm2, _sps2, _lord2, _agnes, _sis2, _maid2 = _widower()
(_p2, _d2), _log2 = _run(_r2, _pm2, _sps2, player_id=_lord2.id)
check("the unwed ruler keeps Adulterer, with a live pair",
      "Adulterer" in _lord2.hidden_traits and len(_p2) == 1, str((_p2, _d2)))
check("...the partner is the MARRIED courtier (never his married sister, never the unwed maid)",
      _sp(_lord2).get("id") == "agnes" and _sp(_agnes).get("id") == "lord",
      str(_sp(_lord2)))
check("...both hold Adulterer", "Adulterer" in _agnes.hidden_traits)
_law2 = getattr(_r2, "law_adulterers", None) or {}
check("...realm.law_adulterers holds the pair, both ways",
      _law2.get("lord") == "agnes" and _law2.get("agnes") == "lord", str(_law2))
_spans2 = pe.forge_marriage_spans(_r2, _sps2)
_since2 = _sp(_lord2).get("since")
check("...the affair is dated inside her marriage (it stood on Jan 1 of that year)",
      isinstance(_since2, int) and any(
          w <= datetime.date(_since2, 1, 1) for w, _e, sp in _spans2.get("agnes", ())
          if sp == "hugh"),
      str((_since2, _spans2.get("agnes"))))
check("...both sides agree on the year", _since2 == _sp(_agnes).get("since"))

# The clamp itself: a wedding last summer dates the affair no earlier than 1066.
_orig_spans = pe.forge_marriage_spans
try:
    pe.forge_marriage_spans = lambda realm, spouse_pairs=None: {
        "agnes": [(datetime.date(1065, 7, 1), None, "hugh")],
        "hugh": [(datetime.date(1065, 7, 1), None, "agnes")]}
    _r2b, _pm2b, _sps2b, _lord2b, _agnes2b, _s, _m = _widower()
    (_p2b, _), _ = _run(_r2b, _pm2b, _sps2b, player_id=_lord2b.id)
finally:
    pe.forge_marriage_spans = _orig_spans
check("a marriage made in July 1065 dates the affair to 1066, not before",
      len(_p2b) == 1 and _sp(_lord2b).get("since") == 1066
      and _sp(_agnes2b).get("since") == 1066, str((_sp(_lord2b), _sp(_agnes2b))))

# ---------------------------------------------------------------------------
print("\n--- 3: widowed ruler + Adulterer, nobody married (a documented limit) ---")
_lord3 = _C("lord", "Osric", "Male", age=40, hidden_traits=["Adulterer"])
_maid3 = _C("maid", "Gytha", "Female", age=24)
_r3 = _Realm([_lord3, _maid3], player=_lord3)
(_p3, _d3), _ = _run(_r3, {}, player_id=_lord3.id)
check("no married soul in the realm -> Adulterer is dropped, never one-sided",
      _p3 == [] and "Adulterer" not in _lord3.hidden_traits
      and ("Osric", "Adulterer") in _d3 and not _sp(_maid3), str((_p3, _d3)))

# ---------------------------------------------------------------------------
print("\n--- 4: an NPC's Incestuous with only opposite-inclined kin ---")
_npc = _C("npc", "Leofric", "Male", age=30, hidden_traits=["Incestuous"])
_bro = _C("bro", "Leofwine", "Male", age=29)                       # he is not drawn to him
_sis4 = _C("sis4", "Leofgifu", "Female", age=27, sexuality="Homosexual")
_pm4 = {}
_kin(_pm4, ["f4", "m4"], _npc, _bro, _sis4)
_r4 = _Realm([_npc, _bro, _sis4])
(_p4, _d4), _ = _run(_r4, _pm4)
check("NPC Incestuous is made to fit: his sister is his partner",
      len(_p4) == 1 and _sp(_npc).get("id") == "sis4" and _sp(_sis4).get("id") == "npc",
      str((_p4, _d4)))
check("...she is made Bisexual and recorded; his brother is untouched",
      _sis4.sexuality == "Bisexual" and _bro.sexuality == "Heterosexual"
      and list(getattr(_r4, "made_bisexual", []) or []) == ["sis4"],
      str((_sis4.sexuality, getattr(_r4, "made_bisexual", None))))

# ---------------------------------------------------------------------------
print("\n--- 5: an Asexual kinswoman is never made to fit ---")
_npc5 = _C("npc5", "Leofric", "Male", age=30, hidden_traits=["Incestuous"])
_sis5 = _C("sis5", "Leofgifu", "Female", age=27, sexuality="Asexual")
_pm5 = {}
_kin(_pm5, ["f5", "m5"], _npc5, _sis5)
_r5 = _Realm([_npc5, _sis5])
(_p5, _d5), _ = _run(_r5, _pm5)
check("Asexual kin -> no pair, the trait goes, she stays Asexual",
      _p5 == [] and "Incestuous" not in _npc5.hidden_traits
      and _sis5.sexuality == "Asexual" and not getattr(_r5, "made_bisexual", None),
      str((_p5, _d5, _sis5.sexuality)))
_lord5 = _C("lord5", "Osric", "Male", age=30, sexuality="Asexual", hidden_traits=["Incestuous"])
_sis5b = _C("sis5b", "Edith", "Female", age=28)
_pm5b = {}
_kin(_pm5b, ["f", "m"], _lord5, _sis5b)
_r5b = _Realm([_lord5, _sis5b], player=_lord5)
(_p5b, _d5b), _ = _run(_r5b, _pm5b, player_id=_lord5.id)
check("an Asexual ruler is dealt no two-way secret, and nobody is made to fit",
      _p5b == [] and _sis5b.sexuality == "Heterosexual", str((_p5b, _d5b)))

# ---------------------------------------------------------------------------
print("\n--- 6: Past loves = Start with lovers, nobody inclined ---")


def _lovers_realm():
    lord = _C("lord6", "Osric", "Male", age=30)
    sis = _C("sis6", "Edith", "Female", age=26)                 # mutual, but KIN
    sis2 = _C("sis6b", "Ealdgyth", "Female", age=24, sexuality="Homosexual")
    cour = _C("cour6", "Mildred", "Female", age=27, sexuality="Homosexual")
    cour2 = _C("cour6b", "Aelfwynn", "Female", age=29, sexuality="Homosexual")
    pm = {}
    _kin(pm, ["f6", "m6"], lord, sis, sis2)
    realm = _Realm([lord, sis, sis2,
                    {"char": cour, "relative_to": lord},
                    {"char": cour2, "relative_to": lord}], player=lord)
    realm.romantic_past = "lovers"
    for c in (sis, sis2, cour, cour2):
        realm.gen_met.add(frozenset((lord.id, c.id)))
    chars = [e["char"] for e in realm.characters]
    return realm, pm, lord, chars, (sis, sis2), (cour, cour2)


def _start(realm, pm, lord, chars):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        got = pe.start_with_lover(realm, lord, chars, None,
                                  lambda a, b: pe.closely_related(pm, a, b))
    return got, buf.getvalue()


_r6, _pm6, _lord6, _ch6, _kin6, _cour6 = _lovers_realm()
_got6, _log6 = _start(_r6, _pm6, _lord6, _ch6)
check("one lover is dealt", _got6 is not None
      and [k for _c, k, _n in _r6.player_bonds].count("lover") == 1, _log6)
check("...never kin (his mutual sister is passed over)",
      _got6 is not None and _got6.id not in {k.id for k in _kin6}, _log6)
check("...made to fit: Bisexual, and recorded",
      _got6 is not None and _got6.sexuality == "Bisexual"
      and list(getattr(_r6, "made_bisexual", []) or []) == [_got6.id], _log6)
check("...only her: the other courtier and the kin keep their sexuality",
      [c.sexuality for c in _cour6 if c is not _got6] == ["Homosexual"]
      and [k.sexuality for k in _kin6] == ["Heterosexual", "Homosexual"])
check("...her heart is floored to the lover rule toward him",
      _got6 is not None and _got6.attractions.get(_lord6.id, 0) >= 80)
_lord6b = _C("lord6b", "Osric", "Male", age=30, sexuality="Asexual")
_c6b = _C("c6b", "Mildred", "Female", age=27)
_r6b = _Realm([_lord6b, _c6b], player=_lord6b)
_r6b.gen_met.add(frozenset((_lord6b.id, _c6b.id)))
_got6b, _ = _start(_r6b, {}, _lord6b, [_lord6b, _c6b])
check("an Asexual ruler is given nobody", _got6b is None and not _r6b.player_bonds)

# ---------------------------------------------------------------------------
print("\n--- 7: Past loves = No lovers ---")


def _bonds_realm(past):
    lord = _C("lord7", "Osric", "Male", age=30)
    lady = _C("lady7", "Mildred", "Female", age=27,
              attractions={"lord7": 95}, opinions={"lord7": 90})
    realm = _Realm([lord, {"char": lady, "relative_to": lord}], player=lord)
    realm.gen_met.add(frozenset((lord.id, lady.id)))
    realm.romantic_past = past
    return realm, lord, [lord, lady]


for _past, _want in (("fate", 1), ("none", 0)):
    _r7, _lord7, _ch7 = _bonds_realm(_past)
    with contextlib.redirect_stdout(io.StringIO()):
        pe.assign_player_bonds(_r7, _lord7, _ch7, None)
        _sv = pe.assign_servant_lovers(_r7, _lord7, None, settle=lambda s, seed: None)
    _n = [k for _c, k, _nm in _r7.player_bonds].count("lover")
    check(f"romantic_past '{_past}': {_want} starting lover(s) from the forge's bonds",
          _n == _want, str(_r7.player_bonds))
    if _past == "none":
        check("...and no servant lover is minted", _sv == [], str(_sv))

# ---------------------------------------------------------------------------
print("\n--- 8: the same inputs twice -> the same result ---")
_ra, _pma, _eia, _ = _eithne()
_rb, _pmb, _eib, _ = _eithne()
_run(_ra, _pma, player_id=_eia.id)
_run(_rb, _pmb, player_id=_eib.id)
check("Eithne's pair is the same twice",
      _sp(_eia) == _sp(_eib) and _ra.made_bisexual == _rb.made_bisexual,
      str((_sp(_eia), _sp(_eib))))
_r6a, _pm6a, _l6a, _ch6a, _, _ = _lovers_realm()
_r6c, _pm6c, _l6c, _ch6c, _, _ = _lovers_realm()
_ga, _ = _start(_r6a, _pm6a, _l6a, _ch6a)
_gc, _ = _start(_r6c, _pm6c, _l6c, _ch6c)
check("the Start-with-lovers lover is the same twice",
      _ga is not None and _gc is not None and _ga.id == _gc.id)

# ---------------------------------------------------------------------------
print("\n--- 9: a mutual candidate exists -> the same pair as before ---")
_npc9 = _C("npc9", "Leofric", "Male", age=30, hidden_traits=["Incestuous"])
_far = _C("far9", "Leofgifu", "Female", age=48)                               # mutual
_twin = _C("twin9", "Leofrun", "Female", age=30, sexuality="Homosexual")       # one-way, nearer
_pm9 = {}
_kin(_pm9, ["f9", "m9"], _npc9, _far, _twin)
_r9 = _Realm([_npc9, _far, _twin])
(_p9, _), _ = _run(_r9, _pm9)
check("the mutual sister is dealt; the nearer one-way twin is not added at all",
      _sp(_npc9).get("id") == "far9" and _twin.sexuality == "Homosexual"
      and not getattr(_r9, "made_bisexual", None), str((_p9, _sp(_npc9))))

# ---------------------------------------------------------------------------
print("\n--- 10: the order a holder's two-way traits are dealt in ---")
_lord10 = _C("lord10", "Osric", "Male", age=30, sexuality="Homosexual",
             hidden_traits=["Against Nature", "Incestuous"])
_bro10 = _C("bro10", "Oswin", "Male", age=28, sexuality="Homosexual")
_pm10 = {}
_kin(_pm10, ["f10", "m10"], _lord10, _bro10)
_r10 = _Realm([_lord10, _bro10], player=_lord10)
(_p10, _d10), _ = _run(_r10, _pm10, player_id=_lord10.id)
check("Incestuous is dealt first, whatever order he clicked them",
      len(_p10) == 1 and _p10[0][2] == "Incestuous", str(_p10))
check("...and a same-sex kin pair keeps his Against Nature, on BOTH of them",
      "Against Nature" in _lord10.hidden_traits and "Against Nature" in _bro10.hidden_traits
      and not _d10, str((_lord10.hidden_traits, _bro10.hidden_traits, _d10)))

# ---------------------------------------------------------------------------
print("\n--- 11: the ruler's chosen Adulterer: tastes are a preference ---")
_r11, _pm11, _sps11, _lord11, _agnes11, _s11, _m11 = _widower()
_r11.player_tastes = {"age_min": 18, "age_max": 25}     # Agnes is 32
(_p11, _d11), _log11 = _run(_r11, _pm11, _sps11, player_id=_lord11.id)
check("no married soul fits his tastes -> the best fit is still his partner",
      len(_p11) == 1 and _sp(_lord11).get("id") == "agnes", str((_p11, _d11)))

# ---------------------------------------------------------------------------
print("\n--- 12: an affair keeps to its own station, mostly (user 11-22) ---")


def _classes(maid_att, lady_att, lord_noble=True, holder_is_player=True):
    lord = _C("lord12", "Osric", "Male", age=40, hidden_traits=["Adulterer"],
              is_noble=lord_noble)
    lady = _C("lady12", "Matilda", "Female", age=34, is_noble=True,
              dob=datetime.date(1031, 3, 1))
    lady_h = _C("ladyh12", "Ralph", "Male", age=40, is_noble=True)
    maid = _C("maid12", "Gytha", "Female", age=33, roles=["Maid"],
              dob=datetime.date(1032, 3, 1))
    maid_h = _C("maidh12", "Wulf", "Male", age=36, roles=["Groom"])
    lord.attractions = {"lady12": lady_att, "maid12": maid_att}
    realm = _Realm([lord, lady, lady_h, maid, maid_h],
                   player=lord if holder_is_player else None)
    sps = [("lady12", "ladyh12"), ("ladyh12", "lady12"),
           ("maid12", "maidh12"), ("maidh12", "maid12")]
    if not holder_is_player:
        # an NPC Adulterer must be wed himself
        wife = _C("wife12", "Aelfgifu", "Female", age=38, is_noble=lord_noble)
        realm.characters.append({"char": wife, "relation": None,
                                 "relative_to": None, "role": "Courtier"})
        sps += [("lord12", "wife12"), ("wife12", "lord12")]
    return realm, sps, lord


_r12, _sps12, _l12 = _classes(maid_att=70, lady_att=40)
_run(_r12, {}, _sps12, player_id=_l12.id)
check("a noble ruler's affair: the married noblewoman over a warmer married maid",
      _sp(_l12).get("id") == "lady12", str(_sp(_l12)))
_r12b, _sps12b, _l12b = _classes(maid_att=100, lady_att=-10)
_run(_r12b, {}, _sps12b, player_id=_l12b.id)
check("...a preference, not a gate: a far stronger pull still crosses the line",
      _sp(_l12b).get("id") == "maid12", str(_sp(_l12b)))
_r12c, _sps12c, _l12c = _classes(maid_att=30, lady_att=60, lord_noble=False,
                                  holder_is_player=False)
_run(_r12c, {}, _sps12c, player_id=None)
check("an NPC commoner's affair keeps to the common folk too",
      _sp(_l12c).get("id") == "maid12", str(_sp(_l12c)))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print("  - " + f)
sys.exit(1 if FAILED else 0)
