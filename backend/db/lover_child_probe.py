"""Probe: the lover's child (the wizard book, B2 — plans/wizard-book.md E7-E13).

Offline, no model (SOVEREIGN_NO_LLM). Two layers:

  IN MEMORY — the rules: the preset roll's odds and the four presets that
  never roll (v); an ineligible pair drops the child and says so (vi); the
  forged bastard stands aside in `order_heirs` (vii); GOLDEN_D9 (viii); the
  enrichment's whole-list secret write keeps a 'Secret Child' entry (iv, E10);
  a lord's own Incestuous secret survives the child's secret untouched (iii);
  the dedicated call is sent the orchestrator's prompt verbatim; E8 spacing;
  a Sterile soul is never either parent (S — a Sterile lord drops the child,
  a Sterile lover gives none to a preset roll and is passed over when asked);
  the lord's tastes gate the forced lover (T, 2026-09-30).

  THE WHOLE PIPELINE — two worlds forged through population_engine.py exactly
  as the wizard forges them (enrich off, no painter), in parallel:
    * SECRET: a male lord with the wizard-chosen hidden trait Incestuous and a
      custom child "by the lover", kept secret — then booted, like
      gen_dead_probe, to read the family map and drive main's lazy
      enrichment write over the lover (E10);
    * PUBLIC: a female lord who bears her lover's child, known to the court.

Scratch goes under SOVEREIGN_PROBE_WORK_DIR when the runner sets it.
"""
import contextlib
import datetime
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASS = 0
FAIL = 0
FAILED = []


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {label}")
    else:
        FAIL += 1
        FAILED.append(label)
        suffix = f" {detail}" if detail else ""
        print(f"FAIL {label}{suffix}")


def _player(**kw):
    base = {
        "first_name": "Aldric", "gender": "Male", "age": 30,
        "ruler_tier": "Count", "capital_name": "Larkhold",
        "sexuality": "Heterosexual",
    }
    base.update(kw)
    return base


SECRET_PARAMS = {
    "world_name": "LoverChildSecret",
    "seed": 929,
    "map": {"num_counties": 20, "num_duchies": 2, "num_kingdoms": 1},
    "player": _player(
        marital_status="married", spouse={"age": 28},
        hidden_traits=["Incestuous"],
        family_preset="custom",
        family_custom={
            "father": True, "mother": True, "brothers": 0, "sisters": 2,
            "sister_ages": [26, 28], "children": 2,
            "child_ages": [None, None], "child_parents": [None, "lover"],
            "lover_child_known": "secret",
        }),
    "enrich": False,
    "portraits": False,
}

PUBLIC_PARAMS = {
    "world_name": "LoverChildPublic",
    "seed": 930,
    "map": {"num_counties": 20, "num_duchies": 2, "num_kingdoms": 1},
    "player": _player(
        first_name="Matilda", gender="Female", age=34,
        marital_status="married", spouse={"age": 36},
        family_preset="custom",
        family_custom={
            "father": True, "mother": True, "brothers": 1, "sisters": 0,
            "children": 1, "child_ages": [None], "child_parents": ["lover"],
            "lover_child_known": "public",
        }),
    "enrich": False,
    "portraits": False,
}


SERVANT_TASTES = {"body_type": "full", "hair": "red", "age_min": 18, "age_max": 24}
SERVANT_PARAMS = {
    "world_name": "LoverChildServant",
    "seed": 931,
    "map": {"num_counties": 20, "num_duchies": 2, "num_kingdoms": 1},
    # A Lustful count whose tastes almost nobody meets: his genuine lovers
    # fall short, and the forced roll mints the servant(s). A lover's child
    # is asked for, so the servant is in its pool. UNWED: since the adultery
    # law (drama arcs round 5) a married lord takes no servant lover.
    "player": _player(
        first_name="Wulfric", traits=["Lustful"],
        marital_status="single",
        tastes=dict(SERVANT_TASTES),
        family_preset="custom",
        family_custom={
            "father": True, "mother": True, "brothers": 1, "sisters": 0,
            "children": 1, "child_ages": [None], "child_parents": ["lover"],
            "lover_child_known": "public",
        }),
    "enrich": False,
    "portraits": False,
}


def _scratch_root():
    root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    if root:
        os.makedirs(root, exist_ok=True)
        return tempfile.mkdtemp(prefix="loverchild_", dir=root)
    return tempfile.mkdtemp(prefix="loverchild_")


def start_forge(params, name, root, servant_chance=None):
    """`servant_chance`: the forge runs with population_engine's
    SERVANT_LOVER_CHANCE set to it (the servant world forces the roll: the
    player id is a uuid4, so the real 50% cannot be steered)."""
    world_dir = os.path.join(root, name)
    os.makedirs(os.path.join(world_dir, "gen"), exist_ok=True)
    params_path = os.path.join(world_dir, "params.json")
    with open(params_path, "w", encoding="utf-8") as f:
        json.dump(params, f)
    env = dict(os.environ)
    env["SOVEREIGN_WORLD_DIR"] = world_dir
    env["SOVEREIGN_NO_LLM"] = "1"
    log = open(os.path.join(world_dir, "forge.log"), "w", encoding="utf-8")
    if servant_chance is None:
        cmd = [sys.executable, "-u", os.path.join(HERE, "population_engine.py"),
               "--params", params_path]
    else:
        cmd = [sys.executable, "-u", "-c",
               "import sys; sys.path.insert(0, %r); "
               "sys.argv = ['population_engine.py', '--params', %r]; "
               "import db.population_engine as pe; "
               "pe.SERVANT_LOVER_CHANCE = %r; pe.main()"
               % (BACKEND, params_path, float(servant_chance))]
    proc = subprocess.Popen(cmd, cwd=HERE, env=env, stdout=log,
                            stderr=subprocess.STDOUT, text=True)
    return {"proc": proc, "dir": world_dir, "log": log, "name": name}


def finish_forge(job):
    try:
        rc = job["proc"].wait(timeout=540)
    except subprocess.TimeoutExpired:
        job["proc"].kill()
        rc = -9
    job["log"].close()
    with open(os.path.join(job["dir"], "forge.log"), encoding="utf-8",
              errors="replace") as f:
        out = f.read()
    check(f"{job['name']}: world generation succeeds", rc == 0, f"rc={rc}")
    if rc != 0:
        print(out[-4000:])
    for line in out.splitlines():
        if "lover_child" in line or "lover's child" in line:
            print(f"  gen: {line.strip()}")
    return rc == 0, out


# ---------------------------------------------------------------------------
# in memory
# ---------------------------------------------------------------------------

def _pp(preset, fc=None):
    return types.SimpleNamespace(family_preset=preset, family_custom=fc or {})


def check_rolls(lc):
    n = 2000
    ids = [f"probe-lord-{i:05d}" for i in range(n)]
    rolled = sum(1 for i in ids if lc.decide(_pp("large_family"), i))
    rate = rolled / n
    check("v: Large Family rolls a lover's child 6%-14% of the time",
          0.06 <= rate <= 0.14, f"{rate:.3f}")
    rate2 = sum(1 for i in ids if lc.decide(_pp("both_parents_alive"), i)) / n
    check("v: Full Hearth rolls it at the same odds (one stream per lord)",
          rate2 == rate, f"{rate2:.3f}")
    secret = sum(1 for i in ids if lc.preset_roll(i)[1]) / n
    check("v: the known/secret draw is 40%-60% secret", 0.40 <= secret <= 0.60,
          f"{secret:.3f}")
    among = [lc.decide(_pp("large_family"), i) for i in ids]
    among = [d for d in among if d]
    s2 = sum(1 for d in among if d["secret"]) / max(1, len(among))
    check("v: ...and among the rolled ones too (25%-75% on ~200)",
          0.25 <= s2 <= 0.75, f"{s2:.3f} of {len(among)}")
    for preset in ("random", "orphan", "widowed_with_heir", "custom"):
        hits = sum(1 for i in ids if lc.decide(_pp(preset), i))
        check(f"v: preset '{preset}' (no lover child named) never rolls one",
              hits == 0, str(hits))
    d = lc.decide(_pp("custom", {"children": 2, "child_parents": [None, "lover"],
                                 "lover_child_known": "public"}), "x")
    check("v: Forge Your Own with a 'lover' child is an explicit request",
          d == {"explicit": True, "secret": False}, repr(d))
    d = lc.decide(_pp("custom", {"children": 1, "child_parents": [None, "lover"]}), "x")
    check("v: a 'lover' entry past the children count asks for nothing", d is None)
    fate = [lc.decide(_pp("custom", {"children": 1, "child_parents": ["lover"]}), i)["secret"]
            for i in ids]
    fs = sum(fate) / n
    check("v: an explicit child left to fate is secret 40%-60%", 0.40 <= fs <= 0.60,
          f"{fs:.3f}")
    # the rolls draw nothing from the global stream
    random.seed(4242)
    before = random.random()
    random.seed(4242)
    for i in ids[:50]:
        lc.decide(_pp("large_family"), i)
    check("v: deciding draws nothing from the global rng", random.random() == before)


def _soul(pe, name, age, gender, **kw):
    from db.generator import generate_character
    c = generate_character(name, age, gender, None, is_noble=True,
                           current_date=pe.START_DATE)
    c.name = name
    c.religion_id = "rel_catholic"
    c.opinions, c.attractions, c.trusts, c.fears, c.esteems = {}, {}, {}, {}, {}
    # generate_character deals Sterile and Homely/Hideous at random, from the
    # global stream, so WHICH soul got them moved whenever an earlier draw
    # count changed (esteem-flags: a 4th visible trait). A scenario here that
    # needs a Sterile lord/lover or an unlovely candidate sets it by hand
    # (kw below); everyone else is made plainly fertile and lovable.
    c.hidden_traits = [t for t in (c.hidden_traits or []) if t != "Sterile"]
    c.physical_traits = [t for t in (c.physical_traits or [])
                         if t not in pe.UNLOVELY_LOOKS]
    for k, v in kw.items():
        setattr(c, k, v)
    return c


def _quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = fn(*a, **kw)
    return out, buf.getvalue()


def _explicit_pp(known="secret"):
    return _pp("custom", {"children": 1, "child_parents": ["lover"],
                          "lover_child_known": known})


def check_ineligible(pe, lc):
    def realm_with(lord, lover):
        r = pe.Realm()
        r.default_religion_id = "rel_catholic"
        r.add(lord, role="Player")
        if lover is not None:
            r.add(lover)
            r.player_bonds = [(lover.id, "lover", lover.name)]
        else:
            r.player_bonds = []
        return r

    lord = _soul(pe, "Lord", 30, "Male")
    same = _soul(pe, "Squire", 28, "Male")
    r = realm_with(lord, same)
    n0 = len(r.characters)
    out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                      parent_links={}, related=lambda a, b: False)
    check("vi: a same-sex pair has no child", out is None and len(r.characters) == n0)
    check("vi: ...and it is logged", "same-sex" in log, log.strip())

    young = _soul(pe, "Young Lord", lc.LORD_MIN_AGE - 1, "Male")
    lady = _soul(pe, "Lady", 25, "Female")
    r = realm_with(young, lady)
    out, log = _quiet(lc.assign_lover_child, r, young, _explicit_pp(),
                      parent_links={}, related=lambda a, b: False)
    check("vi: a lord under the romance floor has no lover's child",
          lc.LORD_MIN_AGE == 18 and out is None, log.strip())
    check("vi: ...and it is logged", f"under {lc.LORD_MIN_AGE}" in log, log.strip())

    r = realm_with(lord, None)
    out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=lambda ok: None)
    check("vi: asked for, but nobody could be its other parent -> dropped",
          out is None and len(r.characters) == 1)
    check("vi: ...and it is logged", "dropped" in log, log.strip())

    # force_player_lover over a pool where nobody is eligible (all men)
    r = realm_with(lord, None)
    for i in range(3):
        m_ = _soul(pe, f"Knight {i}", 30 + i, "Male")
        r.add(m_, relation="Sibling", relative_to=lord)
    r.gen_met = {frozenset((lord.id, e["char"].id)) for e in r.characters}
    chars = [e["char"] for e in r.characters]
    out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=lambda ok: pe.force_player_lover(r, lord, chars, {}, ok))
    check("vi: the forced lover finds nobody when every soul is ineligible",
          out is None and not r.player_bonds, log.strip())

    # fate's roll, no lover -> no child, no forced bond
    rid = next(i for i in (f"roll-{k}" for k in range(5000))
               if lc.decide(_pp("large_family"), i))
    rl = _soul(pe, "Rolled Lord", 30, "Male")
    rl.id = rid
    r = realm_with(rl, None)
    called = []
    out, log = _quiet(lc.assign_lover_child, r, rl, _pp("large_family"),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=lambda ok: called.append(1))
    check("vi: a preset roll with no rolled lover makes no child and forces no lover",
          out is None and not called, log.strip())

    # a kin lover is refused
    sis = _soul(pe, "Sister", 27, "Female")
    r = realm_with(lord, sis)
    out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                      parent_links={}, related=lambda a, b: True)
    check("vi: a lover who is kin (or wed to him) has no lover's child",
          out is None and "kin" in log, log.strip())


def check_sterile(pe, lc):
    """"Sterile" (traits.json: "there will be no heir of your body"; dealt to
    either sex) bars a soul from being EITHER parent of the lover's child.
    Runs after every other in-memory check, so the global rng those draw from
    is untouched; every soul here has its hidden traits set by hand."""
    def soul(name, age, gender, sterile=False, **kw):
        return _soul(pe, name, age, gender, sexuality="Heterosexual",
                     hidden_traits=["Sterile"] if sterile else [],
                     secret_partner=None, **kw)

    def realm_of(lord, lovers, others=()):
        r = pe.Realm()
        r.default_religion_id = "rel_catholic"
        r.add(lord, role="Player")
        for c in list(lovers) + list(others):
            r.add(c)
        r.player_bonds = [(c.id, "lover", c.name) for c in lovers]
        r.gen_met = {frozenset((lord.id, e["char"].id)) for e in r.characters}
        return r

    def forcer(r, lord):
        chars = [e["char"] for e in r.characters]
        return lambda ok: pe.force_player_lover(r, lord, chars, {}, ok)

    rid = next(i for i in (f"sterile-roll-{k}" for k in range(5000))
               if lc.decide(_pp("large_family"), i))

    # the rule itself, both sexes
    lord = soul("Lord", 30, "Male")
    barren = soul("Barren Lady", 25, "Female", sterile=True)
    check("S: pair_problem refuses a Sterile woman as the mother",
          "Sterile" in (lc.pair_problem(lord, barren) or ""),
          repr(lc.pair_problem(lord, barren)))
    lady_lord = soul("Lady Lord", 30, "Female")
    gelding = soul("Barren Knight", 32, "Male", sterile=True)
    check("S: pair_problem refuses a Sterile man as the father",
          "Sterile" in (lc.pair_problem(lady_lord, gelding) or ""),
          repr(lc.pair_problem(lady_lord, gelding)))
    check("S: a fertile pair still has no problem",
          lc.pair_problem(lord, soul("Fair Lady", 25, "Female")) is None)

    # preset roll, Sterile rolled lover (a woman) -> no child, no forced lover
    lord = soul("Rolled Lord", 30, "Male")
    lord.id = rid
    barren = soul("Barren Mistress", 25, "Female", sterile=True)
    r = realm_of(lord, [barren])
    n0, called = len(r.characters), []
    out, log = _quiet(lc.assign_lover_child, r, lord, _pp("large_family"),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=lambda ok: called.append(1))
    check("S: a preset roll with a Sterile lover makes no child",
          out is None and len(r.characters) == n0 and not called, log.strip())
    check("S: ...and it is logged as her sterility",
          "dropped" in log and "Sterile" in log, log.strip())

    # preset roll, female lord, Sterile rolled lover (a man) -> no child
    lady_lord = soul("Rolled Lady", 30, "Female")
    lady_lord.id = rid
    gelding = soul("Barren Swain", 32, "Male", sterile=True)
    r = realm_of(lady_lord, [gelding])
    out, log = _quiet(lc.assign_lover_child, r, lady_lord, _pp("large_family"),
                      parent_links={}, related=lambda a, b: False)
    check("S: a Sterile man is never the father (preset roll, female lord)",
          out is None and "Sterile" in log, log.strip())

    # explicit, Sterile rolled lover -> passed over for the forced candidate
    lord = soul("Asking Lord", 30, "Male")
    barren = soul("Barren Wench", 24, "Female", sterile=True)
    fair = soul("Fair Maid", 23, "Female")
    r = realm_of(lord, [barren], others=[fair])
    out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=forcer(r, lord))
    check("S: asked for, a Sterile rolled lover is passed over for the next candidate",
          out is not None and out[1] is fair and out[0].gen_coparent_id == fair.id,
          log.strip())
    check("S: ...the Sterile woman is not its mother, and the pass-over is logged",
          out is not None and out[0].gen_coparent_id != barren.id
          and "Barren Wench is the lord's lover but Sterile" in log, log.strip())
    check("S: ...and the forced lover is bonded as his lover",
          (fair.id, "lover", fair.name) in (r.player_bonds or []), repr(r.player_bonds))

    # explicit, a second ROLLED lover who is fertile is taken before any force
    lord = soul("Twice Loved Lord", 30, "Male")
    barren = soul("Barren Rose", 24, "Female", sterile=True)
    second = soul("Second Rose", 26, "Female")
    r = realm_of(lord, [barren, second])
    called = []
    out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=lambda ok: called.append(1))
    check("S: asked for, the next ROLLED lover (fertile) is taken, nobody forced",
          out is not None and out[1] is second and not called, log.strip())

    # explicit, no rolled lover: the eligibility callback refuses a Sterile soul
    # even when she ranks first (warmest to him)
    lord = soul("Lonely Lord", 30, "Male")
    barren = soul("Barren Belle", 24, "Female", sterile=True)
    fair = soul("Plain Belle", 24, "Female")
    barren.attractions[lord.id] = 100
    fair.attractions[lord.id] = 10
    r = realm_of(lord, [], others=[barren, fair])
    out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=forcer(r, lord))
    check("S: the forced lover is never Sterile, however warm she is",
          out is not None and out[1] is fair
          and barren.id not in {c for c, _k, _n in r.player_bonds}, log.strip())

    # explicit, female lord, Sterile rolled man -> the next man fathers it
    lady_lord = soul("Asking Lady", 30, "Female")
    gelding = soul("Barren Groom", 33, "Male", sterile=True)
    stout = soul("Stout Groom", 31, "Male")
    r = realm_of(lady_lord, [gelding], others=[stout])
    out, log = _quiet(lc.assign_lover_child, r, lady_lord, _explicit_pp(),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=forcer(r, lady_lord))
    check("S: a Sterile man is never the father (asked for, female lord)",
          out is not None and out[1] is stout and out[0].gen_coparent_id == stout.id,
          log.strip())

    # a Sterile LORD: the request drops cleanly, logged, and nobody is forced
    for sex, partner_sex in (("Male", "Female"), ("Female", "Male")):
        lord = soul(f"Sterile {sex} Lord", 30, sex, sterile=True)
        fair = soul(f"Fertile {partner_sex}", 27, partner_sex)
        r = realm_of(lord, [fair])
        n0, called = len(r.characters), []
        out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                          parent_links={}, related=lambda a, b: False,
                          force_lover=lambda ok: called.append(1))
        check(f"S: a Sterile {sex.lower()} lord's lover's child (asked for) is dropped",
              out is None and len(r.characters) == n0 and not called, log.strip())
        check(f"S: ...with the log line naming the lord's sterility ({sex.lower()})",
              "is dropped: the lord is Sterile" in log, log.strip())
    lord = soul("Sterile Rolled Lord", 30, "Male", sterile=True)
    lord.id = rid
    r = realm_of(lord, [soul("Fertile Mistress", 25, "Female")])
    out, log = _quiet(lc.assign_lover_child, r, lord, _pp("large_family"),
                      parent_links={}, related=lambda a, b: False)
    check("S: a Sterile lord's rolled lover's child is dropped too, logged",
          out is None and "the lord is Sterile" in log, log.strip())
    lord = soul("Sterile Lonely Lord", 30, "Male", sterile=True)
    fair = soul("Unforced Lady", 25, "Female")
    r = realm_of(lord, [], others=[fair])
    out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=forcer(r, lord))
    check("S: a Sterile lord with no rolled lover force-bonds nobody",
          out is None and not r.player_bonds and "the lord is Sterile" in log,
          log.strip())


def check_tastes_gate(pe, lc):
    """T — THE LORD'S TASTES ARE A GATE (user, 2026-09-30: "I'd rather one
    less lover if there really isn't anyone else eligible"). The playtest: a
    20-year-old count with tastes 18-36 was force-bonded to a 47-year-old
    Court Volkhv for the lover's child he asked for. Runs last of the
    in-memory checks; every soul's hidden traits are set by hand."""
    def soul(name, age, gender, **kw):
        return _soul(pe, name, age, gender, sexuality="Heterosexual",
                     hidden_traits=[], secret_partner=None, **kw)

    def realm_of(lord, others, tastes):
        r = pe.Realm()
        r.default_religion_id = "rel_catholic"
        r.add(lord, role="Player")
        for c in others:
            r.add(c)
        r.player_bonds = []
        r.gen_met = {frozenset((lord.id, e["char"].id)) for e in r.characters}
        r.player_tastes = dict(tastes)
        return r

    def run(r, lord):
        chars = [e["char"] for e in r.characters]
        return _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=lambda ok: pe.force_player_lover(r, lord, chars, {}, ok))

    window = {"age_min": 18, "age_max": 36}
    lord = soul("Young Count", 20, "Male")
    volkhv = soul("Court Volkhv", 47, "Female")
    volkhv.attractions[lord.id] = 100
    r = realm_of(lord, [volkhv], window)
    n0 = len(r.characters)
    out, log = run(r, lord)
    check("T: asked for, and nobody fits his tastes -> no lover is forced, no child",
          out is None and not r.player_bonds and len(r.characters) == n0, log.strip())
    check("T: ...and the log says it was his tastes",
          "none fits his tastes" in log and "the child is dropped" in log, log.strip())

    lord = soul("Young Count", 20, "Male")
    volkhv = soul("Court Volkhv", 47, "Female")
    maid = soul("Young Maid", 24, "Female")
    volkhv.attractions[lord.id] = 100
    maid.attractions[lord.id] = 5
    r = realm_of(lord, [volkhv, maid], window)
    out, log = run(r, lord)
    check("T: the one who fits his tastes is forced, however much warmer the other",
          out is not None and out[1] is maid
          and [c for c, _k, _n in r.player_bonds] == [maid.id], log.strip())

    lord = soul("Young Count", 20, "Male")
    volkhv = soul("Court Volkhv", 47, "Female")
    maid = soul("Young Maid", 24, "Female")
    volkhv.attractions[lord.id] = 100
    maid.attractions[lord.id] = 5
    r = realm_of(lord, [volkhv, maid], {})
    out, log = run(r, lord)
    check("T: blank tastes force today's pick (the warmest, whatever her age)",
          [c for c, _k, _n in r.player_bonds] == [volkhv.id], log.strip())

    # A SET HAIR TASTE BINDS; A BLANK ONE IS NO PREFERENCE (user, 2026-09-30:
    # "if the player picks something, then that is binding, but if they leave
    # it blank, then there is no preference").
    def with_hair(c, hair, shape="average", fat="average"):
        p = json.loads(c.physique) if c.physique else {}
        p.update({"hair_colour": hair, "body_shape": shape, "body_fat": fat})
        c.physique = json.dumps(p)
        return c

    lord = soul("Young Count", 20, "Male")
    maid = with_hair(soul("Young Maid", 24, "Female"), "brown")
    maid.attractions[lord.id] = 5
    r = realm_of(lord, [maid], {"hair": "red", **window})
    n0 = len(r.characters)
    out, log = run(r, lord)
    check("T: a set hair taste she misses -> she is not forced, no child",
          out is None and not r.player_bonds and len(r.characters) == n0, log.strip())

    lord = soul("Young Count", 20, "Male")
    warm = with_hair(soul("Warm Maid", 24, "Female"), "brown")
    red = with_hair(soul("Red Maid", 26, "Female"), "red")
    warm.attractions[lord.id] = 90
    red.attractions[lord.id] = 5
    r = realm_of(lord, [warm, red], {"hair": "red", **window})
    out, log = run(r, lord)
    check("T: the one whose hair meets his taste is forced, however much warmer the other",
          [c for c, _k, _n in r.player_bonds] == [red.id], log.strip())

    lord = soul("Young Count", 20, "Male")
    warm = with_hair(soul("Warm Maid", 24, "Female"), "brown")
    red = with_hair(soul("Red Maid", 26, "Female"), "red")
    warm.attractions[lord.id] = 90
    red.attractions[lord.id] = 5
    r = realm_of(lord, [warm, red], {"hair": "any", **window})
    out, log = run(r, lord)
    check("T: blank hair excludes nobody (the warmest is forced)",
          [c for c, _k, _n in r.player_bonds] == [warm.id], log.strip())

    # NEVER A HOMELY OR HIDEOUS FORCED LOVER, tastes set or blank (user,
    # 2026-09-30: "excluding homely and ugly (hideous) from the selection").
    for looks in ("Homely", "Hideous"):
        for tastes in ({}, window):
            lord = soul("Young Count", 20, "Male")
            ugly = soul("Plain Maid", 24, "Female", physical_traits=[looks])
            fair = soul("Fair Maid", 25, "Female", physical_traits=[])
            ugly.attractions[lord.id] = 100
            fair.attractions[lord.id] = 5
            r = realm_of(lord, [ugly, fair], tastes)
            out, log = run(r, lord)
            check(f"T: a {looks} soul is never forced ({'tastes set' if tastes else 'blank tastes'})",
                  [c for c, _k, _n in r.player_bonds] == [fair.id]
                  and out is not None and out[1] is fair, log.strip())

    lord = soul("Young Count", 20, "Male")
    red = with_hair(soul("Red Maid", 26, "Female"), "red", "average", "average")
    red.attractions[lord.id] = 90
    r = realm_of(lord, [red], {"hair": "red", "body_type": "slender"})
    n0 = len(r.characters)
    out, log = run(r, lord)
    check("T: a body-type mismatch still excludes, hair match or no",
          out is None and not r.player_bonds and len(r.characters) == n0, log.strip())


def _servant_ids(want_fire, n=1, prefix="svt"):
    """Player ids whose servant roll (`servantlover:<id>`) fires / does not."""
    out = []
    for k in range(5000):
        pid = f"{prefix}-{k}"
        fires = random.Random(f"servantlover:{pid}").random() < 0.5
        if fires == want_fire:
            out.append(pid)
            if len(out) >= n:
                break
    return out


def check_servant(pe, lc):
    """SV — THE SERVANT LOVER (user, 2026-09-30: "if, by the end of lover
    selection, there isn't enough lovers that have been picked from the
    organic options (normal 1, lustful 2, not including forced lovers), then
    do a 50% roll for a servant lover"; "If there really were no other picks,
    do 2 servants for a lustful player"; "always make this servant either
    comely (60%) or beautiful (40%)"). In memory, with a stub for the
    pipeline's settle pass (the forge below runs the real one)."""
    from db.household_generator import ROLE_CATALOG, role_key_of
    from db.castle_tier import TIER_BY_TITLE

    def lord_of(pid, traits=(), sexuality="Heterosexual", gender="Male", age=30):
        lord = _soul(pe, "Servant Lord", age, gender, sexuality=sexuality,
                     visible_traits=list(traits), hidden_traits=[], physical_traits=[],
                     secret_partner=None, title_tier="Count")
        lord.id = pid
        return lord

    def realm_of(lord, lovers=(), tastes=None):
        r = pe.Realm()
        r.default_religion_id = "rel_catholic"
        r.add(lord, role="Player")
        for c in lovers:
            r.add(c)
        r.player_bonds = [(c.id, "lover", c.name) for c in lovers]
        r.gen_met = {frozenset((lord.id, c.id)) for c in lovers}
        r.player_tastes = pe._phys_taste.normalise_tastes(tastes or {})
        return r

    def settle(s, seed):
        s.name = f"Servant {s.id[:6]}"
        s.opinions, s.attractions, s.trusts, s.fears, s.esteems = {}, {}, {}, {}, {}

    def run(r, lord):
        rm = {}
        out, log = _quiet(pe.assign_servant_lovers, r, lord, rm, settle)
        return out, log, rm

    def mistress(name="Mistress", age=26):
        return _soul(pe, name, age, "Female", sexuality="Heterosexual",
                     hidden_traits=[], physical_traits=["Comely"], secret_partner=None)

    fire = _servant_ids(True, 60)
    miss = _servant_ids(False, 5)

    # wants met -> no roll at all
    lord = lord_of(fire[0])
    r = realm_of(lord, [mistress()])
    state = random.getstate()
    out, log, _ = run(r, lord)
    check("SV: wants met (1 of 1) -> no roll, no servant, nothing logged",
          out == [] and "servant roll" not in log and len(r.player_bonds) == 1, log.strip())
    check("SV: ...and the global rng is untouched", random.getstate() == state)
    # short, the roll fails -> none, logged
    lord = lord_of(miss[0])
    r = realm_of(lord)
    n0 = len(r.characters)
    state = random.getstate()
    out, log, _ = run(r, lord)
    check("SV: short and the roll fails -> no servant",
          out == [] and len(r.characters) == n0 and not r.player_bonds, log.strip())
    check("SV: ...logged as the roll against 0.5 -> none",
          "0 of 1 lover(s) found; the servant roll:" in log and "-> none" in log, log.strip())
    check("SV: ...and the global rng is untouched (no drift where it does not fire)",
          random.getstate() == state)
    # short, the roll succeeds -> exactly one servant, a lover in every way
    tastes = {"body_type": "full", "hair": "red", "age_min": 20, "age_max": 30}
    lord = lord_of(fire[0])
    r = realm_of(lord, tastes=tastes)
    state = random.getstate()
    out, log, rm = run(r, lord)
    check("SV: short and the roll succeeds -> exactly one servant (a normal lord)",
          len(out) == 1, log.strip())
    check("SV: ...the global rng is restored around the mint", random.getstate() == state)
    if out:
        s = out[0]
        entry = next(e for e in r.characters if e["char"] is s)
        tier = TIER_BY_TITLE["Count"]
        key = role_key_of(s.roles)
        looks = [t for t in s.physical_traits if t in ("Comely", "Beautiful/Handsome",
                                                       "Homely", "Hideous")]
        check("SV: ...recorded as his lover in player_bonds",
              r.player_bonds == [(s.id, "lover", s.name)], repr(r.player_bonds))
        check("SV: ...Comely or Beautiful/Handsome, and nothing plain or ugly",
              looks in (["Comely"], ["Beautiful/Handsome"]), repr(s.physical_traits))
        check("SV: ...passes his lover gate (tastes + looks) by construction",
              pe._player_lover_matches(r, s)
              and pe._phys_taste.tastes_fit(tastes, s)[0], repr((s.age, s.physique[:80])))
        check("SV: ...of the right sex and a sexuality that seeks him (both ways)",
              s.gender == "Female" and pe.is_sexuality_compatible(lord, s)
              and pe.is_sexuality_compatible(s, lord), repr((s.gender, s.sexuality)))
        check("SV: ...holds a household post the keep's staffing counts",
              key in ROLE_CATALOG and ROLE_CATALOG[key]["rank"] in ("low", "skilled")
              and ROLE_CATALOG[key]["counts"][tier - 1] > 0
              and entry["role"] == ROLE_CATALOG[key]["title"], repr((s.roles, key)))
        check("SV: ...a commoner of his household, of his faith — not kin",
              not s.is_noble and s.religion_id == lord.religion_id
              and entry["relative_to"] is lord and entry["relation"] is None
              and s.id not in pe.build_close_kin_map(r)
              and s.id not in pe._gen_parent_links(r)
              and not pe.closely_related(pe.build_close_kin_map(r), lord.id, s.id),
              repr((entry["relation"], s.is_noble)))
        check("SV: ...met, drawn to him >= 80 and not past forgiving",
              frozenset((lord.id, s.id)) in r.gen_met
              and s.attractions.get(lord.id, 0) >= 80
              and s.opinions.get(lord.id, 0) >= pe.LOVER_MIN_OPINION)
        check("SV: ...an eager soul of the intro (relative_to the lord)",
              pe.enrich_tier.tier_for_entry(entry, lord.id) == pe.enrich_tier.TIER_EAGER)
        check("SV: ...and the log names the roll and the servant",
              "0 of 1 lover(s) found; the servant roll:" in log and "-> a servant lover" in log
              and f"[bonds] the servant lover: {s.name}, {entry['role']}, {s.age}, "
              in log, log.strip())
    # Lustful: 0 genuine -> exactly two, in two posts; 1 genuine -> exactly one
    lord = lord_of(fire[1], traits=["Lustful"])
    r = realm_of(lord)
    out, log, _ = run(r, lord)
    check("SV: a Lustful lord with no genuine lover -> exactly two servants",
          len(out) == 2 and len({s.id for s in out}) == 2
          and len({role_key_of(s.roles) for s in out}) == 2
          and [k for _c, k, _n in r.player_bonds] == ["lover", "lover"], log.strip())
    check("SV: ...logged as 2 servant lovers", "-> 2 servant lovers" in log, log.strip())
    lord = lord_of(fire[1], traits=["Lustful"])
    r = realm_of(lord, [mistress()])
    out, log, _ = run(r, lord)
    check("SV: a Lustful lord with one genuine lover -> exactly one servant",
          len(out) == 1 and len(r.player_bonds) == 2, log.strip())
    over = []
    for pid in fire[:20]:
        lord = lord_of(pid)
        r = realm_of(lord)
        out, _l, _ = run(r, lord)
        if len(out) > 1:
            over.append(pid)
    check("SV: a normal lord never gets more than one", not over, repr(over))
    # Chaste -> never; Asexual -> never
    for traits, sx, why in ((["Chaste"], "Heterosexual", "Chaste"), ((), "Asexual", "Asexual")):
        lord = lord_of(fire[2], traits=traits, sexuality=sx)
        r = realm_of(lord)
        out, log, _ = run(r, lord)
        check(f"SV: a {why} lord never gets one (even on a roll that would fire)",
              out == [] and not r.player_bonds, log.strip())
    # deterministic per player id
    def draw(pid, traits=()):
        lord = lord_of(pid, traits=traits)
        r = realm_of(lord, tastes=tastes)
        out, _l, _ = run(r, lord)
        return [(s.gender, s.age, role_key_of(s.roles),
                 [t for t in s.physical_traits if t in ("Comely", "Beautiful/Handsome")])
                for s in out]
    check("SV: the same lord id deals the same servant(s) — sex, age, post, looks",
          all(draw(p, ["Lustful"]) == draw(p, ["Lustful"]) for p in fire[:6])
          and draw(fire[0]) and draw(fire[0]) == draw(fire[0]))
    # sexuality: a Homosexual lord's servant is of his sex; a Bisexual lord's either
    lord = lord_of(fire[3], sexuality="Homosexual")
    r = realm_of(lord)
    out, log, _ = run(r, lord)
    check("SV: a Homosexual lord's servant is a man who seeks men",
          len(out) == 1 and out[0].gender == "Male"
          and out[0].sexuality in ("Homosexual", "Bisexual")
          and pe.is_sexuality_compatible(out[0], lord), log.strip())
    sexes = set()
    for pid in fire[:30]:
        lord = lord_of(pid, sexuality="Bisexual")
        r = realm_of(lord)
        out, _l, _ = run(r, lord)
        sexes |= {s.gender for s in out}
    check("SV: a Bisexual lord's servants come of both sexes over lords", sexes == {"Male", "Female"},
          repr(sexes))
    # looks odds and ages
    comely = n = 0
    ages_ok = True
    for pid in fire[:60]:
        lord = lord_of(pid, traits=["Lustful"])
        r = realm_of(lord)
        out, _l, _ = run(r, lord)
        for s in out:
            n += 1
            comely += "Comely" in s.physical_traits
            ages_ok = ages_ok and 16 <= s.age and lord.age - 20 <= s.age <= lord.age + 8
    check("SV: Comely 60% / Beautiful 40% (45%-75% Comely over the servants)",
          n >= 60 and 0.45 <= comely / n <= 0.75, f"{comely}/{n}")
    check("SV: with no age taste, every servant is 16+ and within -20..+8 of him", ages_ok)
    young = []
    for pid in fire[:20]:
        lord = lord_of(pid)
        young += [s.age for s in run(realm_of(lord, tastes={"age_min": 18, "age_max": 19}),
                                     lord)[0]]
    check("SV: with an age taste, every servant is inside it",
          young and all(18 <= a <= 19 for a in young), repr(young))

    # THE LOVER'S CHILD: the servant is in the pool.
    def child_case(pid):
        lord = lord_of(pid, traits=["Lustful"])
        m = mistress()
        r = realm_of(lord, [m])
        run(r, lord)
        r.gen_met |= {frozenset((lord.id, e["char"].id)) for e in r.characters}
        out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp("public"),
                          parent_links={}, related=lambda a, b: False)
        return out, m, r
    picks = {"forge": 0, "servant": 0}
    for pid in fire[:40]:
        out, m, r = child_case(pid)
        if out is None:
            continue
        picks["forge" if out[1] is m else "servant"] += 1
    check("SV: a lover's child asked for: over lords, the forge lover AND the servant are "
          "each its other parent", picks["forge"] > 0 and picks["servant"] > 0, repr(picks))
    for pid in fire[4:]:
        lord = lord_of(pid)
        r = realm_of(lord)
        out_s, _l, _ = run(r, lord)
        if out_s and not lc.is_sterile(out_s[0]):
            break
    out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp("secret"),
                      parent_links={}, related=lambda a, b: False,
                      force_lover=lambda ok: None)
    check("SV: the servant alone is the lover's child's other parent (nobody forced)",
          out_s and out is not None and out[1] is out_s[0], log.strip())


def check_incest_parent(pe, lc):
    """I — THE LORD'S INCESTUOUS PARTNER MAY BE ITS OTHER PARENT (user,
    2026-09-30: "It's only the incestuous possibility that needs fixing";
    asked whether she should always win, "No, a fair roll is ok"). For a
    SECRET child only; a fair roll on `loverchild:mother:<id>` among her and
    the rolled lovers. Runs after every other in-memory check."""
    from db import secret_store as ss

    def soul(name, age, gender, traits=(), **kw):
        return _soul(pe, name, age, gender, sexuality="Heterosexual",
                     hidden_traits=list(traits), secret_partner=None, **kw)

    def partner_dict(other, trait="Incestuous"):
        return {"name": other.name, "id": other.id, "trait": trait,
                "age": other.age, "gender": other.gender, "since": 1063,
                "age_at_since": max(16, other.age - 3)}

    def house(lid, sister_age=27, lovers=1, sister_traits=(), trait="Incestuous"):
        lord = soul("Lord Aldric", 30, "Male", [trait])
        lord.id = lid
        sis = soul("Basilia", sister_age, "Female", [trait, *sister_traits])
        loves = [soul(f"Edith {i}", 24 + i, "Female") for i in range(lovers)]
        lord.secret_partner = partner_dict(sis, trait)
        sis.secret_partner = partner_dict(lord, trait)
        r = pe.Realm()
        r.default_religion_id = "rel_catholic"
        r.add(lord, role="Player")
        r.add(sis, relation="Sibling", relative_to=lord)
        for c in loves:
            r.add(c)
        r.player_bonds = [(c.id, "lover", c.name) for c in loves]
        r.gen_met = {frozenset((lord.id, e["char"].id)) for e in r.characters}
        kin = frozenset((lord.id, sis.id))
        return r, lord, sis, loves, (lambda a, b: frozenset((a, b)) == kin)

    def run(r, lord, related, pp=None, **kw):
        return _quiet(lc.assign_lover_child, r, lord, pp or _explicit_pp(),
                      parent_links=pe._gen_parent_links(r), related=related,
                      start=pe.START_DATE, **kw)

    # (a) ONE ELIGIBLE CANDIDATE -> TODAY'S PICK.
    # No incest partner, two rolled lovers: the FIRST, and no roll at all.
    firsts = 0
    for i in range(30):
        r, lord, sis, loves, rel = house(f"a-lord-{i}", lovers=2)
        lord.secret_partner = None
        want = lc.first_rolled_lover(r, lord, rel, skip_sterile=True)
        out, log = run(r, lord, rel)
        firsts += (out is not None and out[1] is want is loves[0]
                   and "drawn from" not in log)
    check("I(a): no incest partner -> the FIRST rolled lover, never a roll (30 lords)",
          firsts == 30, str(firsts))
    # Her there but ineligible (Sterile), one rolled lover: that lover.
    r, lord, sis, loves, rel = house("a-lord-sterile", sister_traits=["Sterile"])
    want = lc.first_rolled_lover(r, lord, rel, skip_sterile=True)
    out, log = run(r, lord, rel)
    check("I(a): one eligible candidate (his secret is Sterile) -> today's pick",
          out is not None and out[1] is want is loves[0] and "Sterile" in log,
          log.strip())
    # Her the only eligible soul, asked for: she is the parent, nobody forced.
    r, lord, sis, loves, rel = house("a-lord-alone", lovers=0)
    called = []
    out, log = run(r, lord, rel, force_lover=lambda ok: called.append(1))
    check("I(a): his secret the only eligible soul (asked for) -> she, and no lover is forced",
          out is not None and out[1] is sis and not called
          and "drawn from 1 lover(s)" in log, log.strip())

    # (b) A FAIR ROLL, deterministic per lord.
    n, picks = 120, {"sis": 0, "lover": 0}
    stable = True
    for i in range(n):
        r, lord, sis, loves, rel = house(f"b-lord-{i}")
        out, log = run(r, lord, rel)
        if out is None:
            stable = False
            continue
        picks["sis" if out[1] is sis else "lover"] += 1
        r2, lord2, sis2, loves2, rel2 = house(f"b-lord-{i}")
        out2, _ = run(r2, lord2, rel2)
        if out2 is None or (out2[1] is sis2) != (out[1] is sis):
            stable = False
    check("I(b): forge lover + his secret (secret child): both reachable, a fair share each",
          0.30 * n <= picks["sis"] <= 0.70 * n and 0.30 * n <= picks["lover"] <= 0.70 * n,
          str(picks))
    check("I(b): ...and the draw is the same every time for the same lord", stable)
    r, lord, sis, loves, rel = house("b-lord-log")
    out, log = run(r, lord, rel)
    check("I(b): the draw is logged with both candidates and the pick",
          "drawn from 2 lover(s): Edith 0 (forge lover), Basilia (his secret, kin): "
          in log, log.strip())
    random.seed(9191)
    before = random.getstate()
    r, lord, sis, loves, rel = house("b-lord-rng")
    random.seed(9191)
    run(r, lord, rel)
    check("I(b): the roll draws nothing from the global rng",
          random.getstate() == before)

    # (c) A PUBLIC child: never by his secret.
    never = True
    for i in range(60):
        r, lord, sis, loves, rel = house(f"c-lord-{i}")
        out, log = run(r, lord, rel, pp=_explicit_pp("public"))
        if out is None or out[1] is sis or "known to the court" not in log:
            never = False
    check("I(c): a PUBLIC child is never by his secret (60 lords)", never)
    r, lord, sis, loves, rel = house("c-lord-alone", lovers=0)
    out, log = run(r, lord, rel, pp=_explicit_pp("public"), force_lover=lambda ok: None)
    check("I(c): ...not even when she is the only soul (the child is dropped)",
          out is None and "known to the court" in log, log.strip())

    # (d) Too young at the child's birth -> not eligible.
    r, lord, sis, loves, rel = house("d-lord", sister_age=15)
    out, log = run(r, lord, rel)
    check("I(d): his secret too young to have borne a child is not eligible",
          out is not None and out[1] is loves[0] and "no age fits" in log
          and "drawn from" not in log, log.strip())
    r, lord, sis, loves, rel = house("d-lord-wed")
    out, log = _quiet(lc.assign_lover_child, r, lord, _explicit_pp(),
                      parent_links={}, related=rel, start=pe.START_DATE,
                      wedded=lambda a, b: frozenset((a, b)) == frozenset((lord.id, sis.id)))
    check("I(d): ...nor one wed to him (spouse or concubine)",
          out is not None and out[1] is loves[0] and "wed to the lord" in log, log.strip())

    # (e) She is the parent: lineage, status, the secret IN ADDITION.
    lid = next(f"e-lord-{i}" for i in range(500)
               if lc._mother_rng(f"e-lord-{i}").choice([0, 1]) == 1)
    r, lord, sis, loves, rel = house(lid)
    pe._apply_enrichment(lord, {"secret": "I have lain with my sister Basilia since 1063."})
    pe._apply_enrichment(sis, {"secret": "I have lain with my brother Aldric since 1063."})
    lord_before, sis_before = ss.load(lord.secret), ss.load(sis.secret)
    lord_sp, sis_sp = dict(lord.secret_partner), dict(sis.secret_partner)
    out, log = run(r, lord, rel)
    ok = out is not None and out[1] is sis
    check("I(e): a lord whose roll lands on his secret: she is the other parent",
          ok, log.strip())
    if ok:
        child = out[0]
        entry = next(e for e in r.characters if e["char"] is child)
        check("I(e): the child is the lord's Child, co-parent his sister, a bastard",
              entry["relation"] == "Child" and entry["relative_to"] is lord
              and child.gen_coparent_id == sis.id
              and child.gen_birth_status == "bastard", repr(child.gen_coparent_id))
        check("I(e): the lineage lane gives it both parents",
              sorted(pe._gen_parent_links(r).get(child.id, [])) == sorted([lord.id, sis.id]))
        lo, hi = lc.child_window(lord, sis)
        check("I(e): its age sits in HER window", lo <= child.age <= hi,
              f"{child.age} in {lo}..{hi}")
        lc.mark_secret(lord, sis, child)
        _quiet(lc.write_secret_entries, r, None)
        sl, ll = ss.load(sis.secret), ss.load(lord.secret)
        check("I(e): she keeps her Incestuous trait AND takes Secret Child",
              sis.hidden_traits == ["Incestuous", lc.SECRET_CHILD], repr(sis.hidden_traits))
        check("I(e): her Incestuous secret is first and unchanged; the child's is IN ADDITION",
              len(sl) == 2 and sl[0] == sis_before[0] and sl[0]["kind"] == "Incestuous"
              and sl[1]["kind"] == lc.SECRET_CHILD and sl[1]["with"] == lord.id, repr(sl))
        check("I(e): the lord likewise, his child's entry 'with' her",
              len(ll) == 2 and ll[0] == lord_before[0]
              and ll[1]["kind"] == lc.SECRET_CHILD and ll[1]["with"] == sis.id, repr(ll))
        check("I(e): both secret_partner dicts are untouched",
              lord.secret_partner == lord_sp and sis.secret_partner == sis_sp)

        # (g) The secret is written as what it is: the model is TOLD the
        # other parent is kin (a sister's child had been written as a
        # stranger's affair — the profile said nothing of blood).
        # This house forges no parents, so only the Sibling ENTRY can say it
        # (a lord forged with neither father nor mother is the same case).
        _pl = pe._gen_parent_links(r)
        lc.mark_secret(lord, sis, child, parent_links=_pl, realm=r)
        check("I(g): each side carries how the other stands to them",
              lord.secret_child.get("other_relation") == "your sister"
              and sis.secret_child.get("other_relation") == "your brother",
              f"{lord.secret_child.get('other_relation')!r} / "
              f"{sis.secret_child.get('other_relation')!r}")
        import llm_util as _lu
        _sent, _orig = [], _lu.chat_json
        _lu.chat_json = lambda client, sys_t, user, **kw: (
            _sent.append((sys_t, json.loads(user))) or {"secret": "x"})
        _env = os.environ.pop("SOVEREIGN_NO_LLM", None)
        try:
            lc.secret_text(object(), lord, sis, lord.secret_child)
        finally:
            _lu.chat_json = _orig
            if _env is not None:
                os.environ["SOVEREIGN_NO_LLM"] = _env
        check("I(g): the model's profile names the relation, and the rule for it rides the prompt",
              _sent and _sent[0][1]["other_parent"].get("relation") == "your sister"
              and "other_parent.relation" in _sent[0][0], repr(_sent[:1])[:300])

    # (g) Not kin: no relation is said.
    _a = _soul(pe, "g-a", 30, "Male")
    _b = _soul(pe, "g-b", 28, "Female")
    check("I(g): a lover who is not kin has no relation",
          lc.kin_word(_a, _b, {_a.id: ["p1"], _b.id: ["p2"]}) is None)
    check("I(g): parent, child and half-sibling are named from each side",
          lc.kin_word(_a, _b, {_a.id: [_b.id]}) == "your mother"
          and lc.kin_word(_b, _a, {_a.id: [_b.id]}) == "your son"
          and lc.kin_word(_a, _b, {_a.id: ["m", "f"], _b.id: ["m", "g"]})
          == "your half-sister"
          and lc.kin_word(_a, _b, {_a.id: ["m", "f"], _b.id: ["m", "f"]})
          == "your sister")

    # (f) An Adulterer partner is never eligible.
    never = True
    for i in range(40):
        r, lord, sis, loves, rel = house(f"f-lord-{i}", trait="Adulterer")
        out, log = run(r, lord, rel)
        if out is None or out[1] is sis or "drawn from" in log:
            never = False
    check("I(f): his Adulterer partner is never the parent (40 lords)", never)
    rid = next(i for i in (f"f-roll-{k}" for k in range(5000))
               if lc.decide(_pp("large_family"), i) and lc.decide(_pp("large_family"), i)["secret"])
    r, lord, sis, loves, rel = house(rid, lovers=0, trait="Adulterer")
    rel = lambda a, b: False                      # not even kin: still never
    out, log = run(r, lord, rel, pp=_pp("large_family"))
    check("I(f): ...even with no other lover (a preset roll makes no child)",
          out is None, log.strip())
    r, lord, sis, loves, rel = house("f-lord-an", lovers=1, trait="Against Nature")
    out, log = run(r, lord, rel)
    check("I(f): nor an Against Nature partner",
          out is not None and out[1] is loves[0] and "drawn from" not in log, log.strip())


def check_spacing(pe, lc):
    start = pe.START_DATE
    lord = _soul(pe, "Lord", 40, "Male")
    mother = _soul(pe, "Mistress", 32, "Female")
    kids = []
    for i, age in enumerate((3, 6, 9)):
        k = _soul(pe, f"Her Child {i}", age, "Male")
        k.dob = lc._ann(start, age) - datetime.timedelta(days=100)
        kids.append(k)
    r = pe.Realm()
    r.default_religion_id = "rel_catholic"
    r.add(lord, role="Player")
    r.add(mother)
    for k in kids:
        r.add(k)
    r.player_bonds = [(mother.id, "lover", mother.name)]
    links = {k.id: [mother.id] for k in kids}
    rid = next(i for i in (f"space-{k}" for k in range(5000))
               if lc.decide(_pp("large_family"), i))
    lord.id = rid
    r.player_bonds = [(mother.id, "lover", mother.name)]
    out, log = _quiet(lc.assign_lover_child, r, lord, _pp("large_family"),
                      parent_links=links, related=lambda a, b: False,
                      gap_days=pe.BIRTH_GAP_DAYS, start=start)
    check("E8: a rolled lover's child is minted", out is not None, log.strip())
    if out:
        child = out[0]
        gaps = [abs((child.dob - k.dob).days) for k in kids]
        check("E8: its birth sits BIRTH_GAP_DAYS clear of the mother's other births",
              min(gaps) >= pe.BIRTH_GAP_DAYS, str(gaps))
        lo, hi = lc.child_window(lord, mother)
        check("E8: its age is inside the mother's window and <= the lord - 16",
              lo <= child.age <= hi and child.age <= lord.age - 16
              and mother.age - 45 <= child.age <= mother.age - 16,
              f"{child.age} in {lo}..{hi}")
        check("E8: its age is its age on the start date",
              lc.age_on(start, child.dob) == child.age)
        check("B2: relation Child of the lord, co-parent the lover, bastard",
              r.characters[-1]["relation"] == "Child"
              and r.characters[-1]["relative_to"] is lord
              and child.gen_coparent_id == mother.id
              and child.gen_birth_status == "bastard")

    # impossible: a womb crowded every 50 days across the whole window
    lord2 = _soul(pe, "Boy Lord", lc.LORD_MIN_AGE, "Male")
    mom2 = _soul(pe, "Crowded", 33, "Female")
    r = pe.Realm()
    r.default_religion_id = "rel_catholic"
    r.add(lord2, role="Player")
    r.add(mom2)
    r.player_bonds = [(mom2.id, "lover", mom2.name)]
    links, d = {}, start
    lo = lc._ann(start, 2)
    while d > lo:
        k = _soul(pe, "Crowd", 0, "Female")
        k.dob = d
        r.add(k)
        links[k.id] = [mom2.id]
        d -= datetime.timedelta(days=50)
    out, log = _quiet(lc.assign_lover_child, r, lord2, _explicit_pp(),
                      parent_links=links, related=lambda a, b: False,
                      gap_days=pe.BIRTH_GAP_DAYS, start=start)
    check("E8: no birthday 60 days clear -> dropped, never squeezed to a day",
          out is None and "no birthday fits" in log, log.strip())


def check_heirs():
    from db.death_engine import order_heirs
    d = datetime.date
    kids = [
        {"cid": "bastard", "dob": d(1050, 1, 1), "gender": "Male",
         "birth_status": "bastard"},
        {"cid": "trueborn", "dob": d(1055, 1, 1), "gender": "Male",
         "birth_status": "legitimate"},
        {"cid": "daughter", "dob": d(1052, 1, 1), "gender": "Female"},
    ]
    for law in ("Agnatic-Cognatic Primogeniture", "Primogeniture",
                "Enatic Primogeniture"):
        ids = [k["cid"] for k in order_heirs(kids, law)]
        check(f"vii: the eldest son, a bastard, stands aside under '{law}'",
              "bastard" not in ids and ids, repr(ids))
    ids = [k["cid"] for k in order_heirs(
        kids, "Agnatic-Cognatic Primogeniture (concubine-born inherit)")]
    check("vii: ...and stands under the concubine-inclusive law", "bastard" in ids)
    kids[0]["birth_status"] = "legitimized"
    ids = [k["cid"] for k in order_heirs(kids, "Agnatic-Cognatic Primogeniture")]
    check("vii: a legitimized bastard inherits", ids[:1] == ["bastard"], repr(ids))


class _FakeMsg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _FakeClient:
    """Records every call; answers the secret-child prompt with a fixed JSON."""

    def __init__(self, reply=None, fail=False):
        self.calls = []
        self.reply = reply
        self.fail = fail
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise RuntimeError("no model in a probe")
        return types.SimpleNamespace(choices=[types.SimpleNamespace(
            message=_FakeMsg(json.dumps(self.reply or {})))])


def check_secret_in_addition(pe, lc):
    from db import secret_store as ss
    lord = _soul(pe, "Lord Aldric", 30, "Male", hidden_traits=["Incestuous"])
    sister = _soul(pe, "Basilia", 27, "Female", hidden_traits=["Sterile"])
    lover = _soul(pe, "Edith", 24, "Female", hidden_traits=["Thief"])
    child = _soul(pe, "Wulfric", 5, "Male")
    child.dob = datetime.date(1060, 6, 1)
    partner = {"name": sister.name, "id": sister.id, "trait": "Incestuous",
               "age": 27, "gender": "Female", "since": 1063, "age_at_since": 27}
    lord.secret_partner = dict(partner)
    r = pe.Realm()
    r.default_religion_id = "rel_catholic"
    for c in (lord, sister, lover, child):
        r.add(c)
    # Pass 3, as the enrichment would write it
    pe._apply_enrichment(lord, {"secret": "I have lain with my sister Basilia since 1063."})
    pe._apply_enrichment(lover, {"secret": "I took a silver cup from the hall."})
    incest_before = ss.load(lord.secret)
    thief_before = ss.load(lover.secret)
    lc.mark_secret(lord, lover, child)
    check("E9: before Pass 3 ends no 'Secret Child' token is on either parent",
          lc.SECRET_CHILD not in lord.hidden_traits
          and lc.SECRET_CHILD not in lover.hidden_traits)
    check("E9: the secret_child dict rides on both parents",
          lord.secret_child["other_id"] == lover.id
          and lover.secret_child["other_id"] == lord.id
          and lord.secret_child["child_name"] == "Wulfric"
          and lord.secret_child["year_born"] == 1060)
    n, _log = _quiet(lc.write_secret_entries, r, None)
    check("iii: both parents take the secret", n == 2)
    lord_list = ss.load(lord.secret)
    check("iii: the lord keeps BOTH traits, the chosen one first",
          lord.hidden_traits == ["Incestuous", lc.SECRET_CHILD], repr(lord.hidden_traits))
    check("iii: the lord keeps BOTH secrets; the incest one unchanged and first",
          len(lord_list) == 2 and lord_list[0] == incest_before[0], repr(lord_list))
    check("iii: the incest secret still names its partner",
          lord_list[0]["kind"] == "Incestuous" and lord_list[0]["with"] == sister.id)
    check("iii: secret_partner is untouched", lord.secret_partner == partner)
    check("ii: the lord's child entry: kind, with the lover, since the birth year",
          lord_list[1]["kind"] == lc.SECRET_CHILD and lord_list[1]["with"] == lover.id
          and lord_list[1]["since"] == 1060)
    check("ii: the no-model entry is the plain sentence naming the child and the lover",
          lord_list[1]["text"] == "Has a child, Wulfric, born 1060, by Edith.",
          repr(lord_list[1]["text"]))
    lov_list = ss.load(lover.secret)
    check("ii: the lover keeps her own secret and takes the child's too",
          len(lov_list) == 2 and lov_list[0] == thief_before[0]
          and lov_list[1]["with"] == lord.id
          and lov_list[1]["text"] == "Has a child, Wulfric, born 1060, by Lord Aldric."
          and lover.hidden_traits == ["Thief", lc.SECRET_CHILD])
    check("ii: the truth door finds it", ss.truth_of(lord.secret, lc.SECRET_CHILD, lover.id) == 1)

    # (iv) E10: a later whole-list enrichment write keeps the entry
    pe._apply_enrichment(lover, {"secret": "I owe the miller four shillings."})
    after = ss.load(lover.secret)
    check("iv/E10: re-enriching the lover keeps her 'Secret Child' entry",
          any(e["kind"] == lc.SECRET_CHILD and e["with"] == lord.id for e in after)
          and after[0]["text"] == "I owe the miller four shillings.", repr(after))
    check("E9: the re-enrichment's own kind is never 'Secret Child'",
          after[0]["kind"] == "Thief", repr(after[0]))
    prof = pe._build_profile({"char": lover, "role": None, "relation": None,
                              "relative_to": None}, {})
    check("E9: the enrichment profile's hidden traits skip 'Secret Child'",
          prof["hidden_traits"] == ["Thief"], repr(prof["hidden_traits"]))
    only = _soul(pe, "Only Child-Secret", 30, "Male",
                 hidden_traits=[lc.SECRET_CHILD])
    prof = pe._build_profile({"char": only, "role": None, "relation": None,
                              "relative_to": None}, {})
    check("E9: a soul whose only hidden trait is 'Secret Child' goes to the model with none",
          prof["hidden_traits"] == [], repr(prof.get("hidden_traits")))
    only.secret = ""
    pe._apply_enrichment(only, {"secret": "I owe the smith four shillings."})
    check("E9: ...and its own secret's kind is its dealt domain, not 'Secret Child'",
          ss.load(only.secret)[0]["kind"] not in (None, lc.SECRET_CHILD),
          repr(ss.load(only.secret)))
    # the failure path of a batch (every call throws) keeps it too
    entry = {"char": lover, "role": None, "relation": None, "relative_to": None}
    _quiet(pe._enrich_batch, _FakeClient(fail=True), [entry], "", "", {},
           skip_batch=True)
    kept = ss.load(lover.secret)
    check("iv/E10: the enrichment failure path keeps the entry and nothing else",
          len(kept) == 1 and kept[0]["kind"] == lc.SECRET_CHILD, repr(kept))

    # the dedicated call, with a model: the orchestrator's prompt, verbatim
    fake = _FakeClient(reply={"secret": "I keep a boy at the shepherd's widow's."})
    lord2 = _soul(pe, "Lord Two", 35, "Male")
    lover2 = _soul(pe, "Mistress Two", 29, "Female")
    kid2 = _soul(pe, "Kid Two", 4, "Female")
    kid2.dob = datetime.date(1061, 3, 1)
    r2 = pe.Realm()
    for c in (lord2, lover2, kid2):
        r2.add(c)
    lc.mark_secret(lord2, lover2, kid2)
    saved = os.environ.pop("SOVEREIGN_NO_LLM", None)
    try:
        _quiet(lc.write_secret_entries, r2, fake)
    finally:
        if saved is not None:
            os.environ["SOVEREIGN_NO_LLM"] = saved
    check("the dedicated call runs once per parent", len(fake.calls) == 2)
    if fake.calls:
        c0 = fake.calls[0]
        msgs = c0.get("messages") or []
        user = json.loads(msgs[1]["content"]) if len(msgs) > 1 else {}
        check("the call carries SECRET_CHILD_SYSTEM verbatim",
              msgs and msgs[0]["content"] == lc.SECRET_CHILD_SYSTEM)
        check("the call's user message has you / other_parent / child (with its home) / year_born / faith",
              set(user) == {"you", "other_parent", "child", "year_born", "faith"}
              and set(user["you"]) == {"name", "age", "gender", "station"}
              and set(user["child"]) == {"name", "gender", "age", "home"}
              and user["year_born"] == 1061, repr(user))
        check("the call uses temperature 0.75, 400 tokens, 45 s",
              c0.get("temperature") == 0.75 and c0.get("max_tokens") == 400
              and c0.get("timeout") == 45.0)
    got = ss.load(lord2.secret)
    check("the model's words become the entry's text",
          got and got[-1]["text"] == "I keep a boy at the shepherd's widow's.", repr(got))
    # a failed call falls back to the plain sentence
    lord3 = _soul(pe, "Lord Three", 35, "Male")
    lover3 = _soul(pe, "Mistress Three", 29, "Female")
    r3 = pe.Realm()
    for c in (lord3, lover3, kid2):
        r3.add(c)
    lc.mark_secret(lord3, lover3, kid2)
    saved = os.environ.pop("SOVEREIGN_NO_LLM", None)
    try:
        _quiet(lc.write_secret_entries, r3, _FakeClient(fail=True))
    finally:
        if saved is not None:
            os.environ["SOVEREIGN_NO_LLM"] = saved
    got = ss.load(lord3.secret)
    check("a failed call falls back to the plain sentence",
          got and got[-1]["text"] == "Has a child, Kid Two, born 1061, by Mistress Three.",
          repr(got))


def check_harmoniser_idempotent(pe):
    random.seed(515)
    realm = pe.Realm()
    realm.default_religion_id = "rel_catholic"
    from db.generator import generate_character
    lord = generate_character("Lord", 40, "Male", "Count", is_noble=True,
                              current_date=pe.START_DATE)
    lord.religion_id = "rel_catholic"
    realm.add(lord, role="Player")
    pe.generate_family(realm, lord, preset="large_family", marital_status="married")
    pe.harmonise_gen_skin(realm)
    snap = {e["char"].id: e["char"].physique for e in realm.characters}
    n = pe.harmonise_gen_skin(realm)
    check("E7: the realm harmoniser is idempotent (a rerun changes nothing)",
          n == 0 and snap == {e["char"].id: e["char"].physique for e in realm.characters},
          f"{n} changed")


def check_d9():
    import kin_ages_probe as kap
    from db import population_engine as pe
    d = kap.family_digest(pe)
    check("viii: GOLDEN_D9 — the non-custom families forge exactly as before",
          d == kap.GOLDEN_D9, d)


# ---------------------------------------------------------------------------
# the whole pipeline
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def check_public_world(world_dir):
    import kuzu
    from db import secret_store as ss
    db = kuzu.Database(os.path.join(world_dir, "world.kuzu"))
    conn = kuzu.Connection(db)
    try:
        pid, pgender = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                                   "RETURN p.id, p.gender")[0]

        # NPC COUPLES AT 80/40 (2026-09-30): the forge never pairs two souls
        # whose sexuality refuses the other, nor close kin — the 40 side can
        # no longer be trusted to keep them out by arithmetic. Secret-scandal
        # pairs (Incestuous and the rest) are dealt elsewhere and excepted.
        from db.population_engine import is_sexuality_compatible as _isc
        from types import SimpleNamespace as _NS
        _par = {}
        for p_, c_ in _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                                  "RETURN p.id, c.id"):
            _par.setdefault(c_, set()).add(p_)
        _pairs = _rows(conn, "MATCH (a:Character)-[:IS_LOVER]->(b:Character) "
                             "WHERE a.id < b.id AND NOT 'Player' IN a.roles "
                             "AND NOT 'Player' IN b.roles "
                             "RETURN a.id, a.gender, a.sexuality, b.id, b.gender, "
                             "b.sexuality, a.hidden_traits, b.hidden_traits")
        _bad_sx, _bad_kin = [], []
        for a_id, ag, asx, b_id, bg, bsx, ah, bh in _pairs:
            _scandal = bool({"Incestuous", "Adulterer", "Against Nature"}
                            & set((ah or []) + (bh or [])))
            if _scandal:
                continue
            A, B = _NS(gender=ag, sexuality=asx or ""), _NS(gender=bg, sexuality=bsx or "")
            if not (_isc(A, B) and _isc(B, A)):
                _bad_sx.append((a_id, b_id))
            pa, pb = _par.get(a_id, set()), _par.get(b_id, set())
            if a_id in pb or b_id in pa or (pa & pb):
                _bad_kin.append((a_id, b_id))
        check("PUBLIC: no forged NPC couple is a sexuality mismatch",
              not _bad_sx, f"{len(_bad_sx)} of {len(_pairs)}")
        check("PUBLIC: no forged NPC couple is close kin (outside a scandal)",
              not _bad_kin, f"{len(_bad_kin)} of {len(_pairs)}")

        # The LORD's bastards only (AFK-1129): past_dealer deals some NPC a secret bastard of
        # her own in ~1 forge in 8 (the forge's ids are uuid4), which made "exactly one" red.
        kids = _rows(conn, "MATCH (lord:Character)-[:IS_PARENT_OF]->(c:Character) "
                           "WHERE 'Player' IN lord.roles AND c.birth_status = 'bastard' "
                           "RETURN c.id, c.name ORDER BY c.id")
        check("PUBLIC: exactly one bastard is forged", len(kids) == 1, repr(kids))
        if not kids:
            return
        cid = kids[0][0]
        parents = _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
                              "RETURN p.id, p.gender", {"c": cid})
        others = [p for p in parents if p[0] != pid]
        check("PUBLIC: a female lord bears it — she and her lover are its parents",
              pgender == "Female" and len(parents) == 2 and len(others) == 1
              and others[0][1] == "Male", repr(parents))
        from db import death_engine as _de_pub
        check("PUBLIC: a KNOWN bastard is not a secret lover's child to the engine",
              not _de_pub.is_secret_lover_child(conn, cid))
        lover_id = others[0][0] if others else None
        lov = _rows(conn, "MATCH (a:Character {id: $a})-[:IS_LOVER]->(b:Character {id: $b}) "
                          "RETURN a.id", {"a": lover_id, "b": pid})
        check("PUBLIC: the lover bond stands", len(lov) >= 1)
        for who, wid in (("the lord", pid), ("the lover", lover_id)):
            row = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.hidden_traits",
                        {"id": wid})[0]
            row = (row[0], ss.read(conn, wid))   # the secrets are Deeds now
            check(f"PUBLIC: {who} carries no 'Secret Child' trait",
                  "Secret Child" not in (row[0] or []), repr(row[0]))
            check(f"PUBLIC: {who} carries no 'Secret Child' secret entry",
                  not ss.of_kind(row[1], "Secret Child"), repr(row[1]))
    finally:
        conn.close()
        db.close()


def check_servant_world(world_dir, out):
    """SERVANT — the whole forge, model-less, the roll forced to fire: the
    servant lover(s) are minted, bonded, housed at the lord's keep and COUNTED
    by its staffing (one head fewer hired for the post), and stand in the
    lover's child's pool."""
    import re
    import kuzu
    from db import physique as ph
    from db.castle_tier import castle_tier
    from db.generate_rulers import _seat_for
    from db.household_generator import ROLE_CATALOG, _residents, role_key_of
    m = re.search(r"\[bonds\] (\d+) of (\d+) lover\(s\) found; the servant roll: "
                  r"[\d.]+ < 1\.0 -> ", out)
    check("SERVANT: the roll fired and was logged (genuine of wants)", bool(m),
          "\n".join(l for l in out.splitlines() if "[bonds]" in l))
    if not m:
        return
    genuine, wants = int(m.group(1)), int(m.group(2))
    named = re.findall(r"^\[bonds\] the servant lover: (.+?), ([^,]+), (\d+), "
                       r"(Comely|Beautiful/Handsome)\s*$", out, re.M)
    print(f"  gen: {m.group(0)} ... {named}")
    check("SERVANT: one servant per missing lover (Lustful: wants 2)",
          wants == 2 and len(named) == wants - genuine and named, repr((genuine, wants, named)))
    check("SERVANT: housed at the lord's seat before the realm doctors",
          "servant lover(s) housed at the lord's seat" in out)
    db = kuzu.Database(os.path.join(world_dir, "world.kuzu"))
    conn = kuzu.Connection(db)
    try:
        pid, prel = _rows(conn, "MATCH (p:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                                "WHERE 'Player' IN p.roles RETURN p.id, r.id")[0]
        tid = _rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                          "RETURN t.id ORDER BY t.id", {"p": pid})[0][0]
        fort = _seat_for(conn, tid)
        tier = castle_tier(conn, fort)
        res = _residents(conn, fort)
        res_ids = {r["cid"] for r in res}
        lovers = {r[0] for r in _rows(
            conn, "MATCH (a:Character)-[:IS_LOVER]->(b:Character {id: $p}) RETURN a.id",
            {"p": pid})}
        for name, title, age, looks in named:
            rows = _rows(conn, "MATCH (c:Character {name: $n}) RETURN c.id, c.gender, "
                               "c.sexuality, c.physical_traits, c.physique, c.dob, c.roles, "
                               "c.is_noble", {"n": name})
            # A random world can hold a second soul of the same name (seen
            # about 1 run in 4: "Osgyth Baker" twice). The lover is the one
            # with the IS_LOVER edge; a namesake is not a failure of the forge.
            if len(rows) > 1:
                rows = [r for r in rows if r[0] in lovers]
            check(f"SERVANT {name}: one lover of that name in the graph", len(rows) == 1,
                  repr(rows))
            if len(rows) != 1:
                continue
            sid, gender, sexuality, phys, sheet, dob, roles, noble = rows[0]
            key = role_key_of(roles)
            sage = (1066 - dob.year) - ((1, 1) < (dob.month, dob.day))
            check(f"SERVANT {name}: IS_LOVER to the lord", sid in lovers)
            check(f"SERVANT {name}: in the intro cast (the forge's portrait cast)",
                  f"{name} joins the intro cast as the lord's lover" in out)
            check(f"SERVANT {name}: {looks}, and never Homely or Hideous",
                  looks in (phys or []) and not {"Homely", "Hideous"} & set(phys or []),
                  repr(phys))
            check(f"SERVANT {name}: fits his tastes in the forged graph",
                  ph.tastes_fit(SERVANT_TASTES, {"physique": json.loads(sheet or "{}"),
                                                 "age": sage})[0],
                  repr((sage, json.loads(sheet or "{}").get("body_fat"),
                        json.loads(sheet or "{}").get("hair_colour"))))
            check(f"SERVANT {name}: a woman who seeks men (his sexuality)",
                  gender == "Female" and sexuality in ("Heterosexual", "Bisexual"),
                  repr((gender, sexuality)))
            # (A chambermaid may be the one ensure_nursemaids converts while the
            # house holds a babe — she is still that post's head.)
            check(f"SERVANT {name}: a commoner holding a catalog post ({title})",
                  not noble and key in ROLE_CATALOG
                  and (ROLE_CATALOG[key]["title"] == title
                       or (title == "Chambermaid" and key in ("nursemaid", "wet_nurse"))),
                  repr((roles, key)))
            check(f"SERVANT {name}: a resident of the lord's keep", sid in res_ids,
                  repr(_rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l) "
                                   "RETURN l.id, l.type", {"c": sid})))
            kin = _rows(conn, "MATCH (a:Character {id: $a})-[:IS_PARENT_OF|IS_CHILD_OF|"
                              "MARRIED_TO]-(b:Character {id: $b}) RETURN a.id",
                        {"a": sid, "b": pid})
            check(f"SERVANT {name}: no kin or marriage edge to the lord", not kin)
            srel = _rows(conn, "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->"
                               "(r:ReligionNode) RETURN r.id", {"c": sid})
            check(f"SERVANT {name}: of the lord's faith", [r[0] for r in srel] == [prel],
                  repr(srel))
            # THE STAFFING COUNTS HER: the post holds exactly its quota, her
            # included — one head fewer was hired for it.
            # 2026-12-07 (Babies Epic ab1c6ef6): wet_nurse converts out of the chambermaid
            # pool alongside nursemaid (household_generator.py:3029).
            keys = ("chambermaid", "nursemaid", "wet_nurse") if key in ("chambermaid", "nursemaid", "wet_nurse") else (key,)
            held = [r for r in res if role_key_of(r["roles"]) in keys]
            quota = sum(ROLE_CATALOG[k]["counts"][tier - 1] for k in keys)
            check(f"SERVANT {name}: the keep's {key} quota ({quota}) holds her and one "
                  f"fewer hire", len(held) == quota and sid in {r["cid"] for r in held},
                  repr((len(held), quota, tier)))
        # The lover's child: its other parent is one of his lovers.
        kids = _rows(conn, "MATCH (lord:Character)-[:IS_PARENT_OF]->(c:Character) "
                           "WHERE 'Player' IN lord.roles AND c.birth_status = 'bastard' "
                           "RETURN c.id ORDER BY c.id")
        other = []
        if kids:
            other = [r[0] for r in _rows(
                conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
                      "WHERE p.id <> $p RETURN p.id", {"c": kids[0][0], "p": pid})]
        check("SERVANT: the lover's child asked for is born, by one of his lovers",
              len(kids) == 1 and len(other) == 1 and other[0] in lovers,
              repr((kids, other)))
        servant_ids = set()
        for n_ in named:
            servant_ids |= {r[0] for r in _rows(
                conn, "MATCH (c:Character {name: $n}) RETURN c.id", {"n": n_[0]})}
        print(f"  gen: the lover's child's other parent is "
              f"{'a servant' if other and other[0] in servant_ids else 'a forge lover'}")
    finally:
        conn.close()
        db.close()


def check_secret_world(world_dir):
    os.environ["SOVEREIGN_WORLD_DIR"] = world_dir
    os.environ["SOVEREIGN_PROBE_SRC_DB"] = os.path.join(world_dir, "world.kuzu")
    import main as m  # boots the world: migrations + HAS_MET seeding run here
    import player_api
    from db import secret_store as ss
    from db.ages import is_infant

    def rows(q, p=None):
        return _rows(m.conn, q, p)

    pid, pname = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id, p.name")[0]
    kids = rows("MATCH (lord:Character)-[:IS_PARENT_OF]->(c:Character) "
                "WHERE 'Player' IN lord.roles AND c.birth_status = 'bastard' "
                "RETURN c.id, c.name, c.dynasty, c.physique, c.dob, c.gender ORDER BY c.id")
    check("i: exactly one lover's child is forged", len(kids) == 1, repr(kids))
    if not kids:
        return
    cid, cname, cdyn, cphys, cdob, cgender = kids[0]
    age = (1066 - cdob.year) - ((1, 1) < (cdob.month, cdob.day))
    check("i: it is NAMED by the naming pass (no placeholder label, the house's name)",
          cname and "Player's" not in cname and "Lover" not in cname
          and cdyn and cname.endswith(cdyn), repr((cname, cdyn)))
    sheet = json.loads(cphys or "{}")
    true_sheets = [json.loads(r[0] or "{}") for r in rows(
        "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(c:Character) "
        "WHERE c.id <> $c RETURN c.physique", {"p": pid, "c": cid})]
    check("i: it is SHEETED, through the harmoniser like the trueborn child",
          bool(sheet) and all(("skin_line" in sheet) == ("skin_line" in t)
                              for t in true_sheets),
          repr((sorted(sheet), [sorted(t) for t in true_sheets])))
    parents = rows("MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
                   "RETURN p.id, p.name, p.gender", {"c": cid})
    up = rows("MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(p:Character) RETURN p.id",
              {"c": cid})
    others = [p for p in parents if p[0] != pid]
    check("i: IS_PARENT_OF from BOTH the lord and the lover",
          len(parents) == 2 and len(others) == 1 and others[0][2] == "Female",
          repr(parents))
    check("i: IS_CHILD_OF to both", {r[0] for r in up} == {p[0] for p in parents})
    if not others:
        return
    lover_id, lover_name = others[0][0], others[0][1]
    check("i: the IS_LOVER edge to the lord is intact",
          bool(rows("MATCH (a:Character {id: $a})-[:IS_LOVER]->(b:Character {id: $b}) "
                    "RETURN a.id", {"a": lover_id, "b": pid})))
    spouses = {r[0] for r in rows("MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
                                  "RETURN DISTINCT s.id", {"id": pid})}
    check("i: the lover is not his wife", lover_id not in spouses)
    fam = player_api._family_of(pid)
    check("i: the child is in the lord's family map",
          cid in {c for c, _n in fam["Child"]}, repr(fam["Child"]))
    fam_l = player_api._family_of(lover_id)
    check("i: ...and in the lover's", cid in {c for c, _n in fam_l["Child"]})
    heirs = {r[0] for r in rows("MATCH (c:Character)-[:HEIR_TO]->(:TitleNode) RETURN c.id")}
    check("vii: the forged bastard holds no HEIR_TO slot", cid not in heirs)
    # THE HEIR ROLE (2026-10-04): a concubine-inclusive law (Norse/Slavic/Sunni/
    # Tengri) lets an ACKNOWLEDGED bastard keep a place in the line, by design;
    # but the lord's SECRET lover's child was dealt the `Heir` role by the
    # engine's own refresh — a label that surfaces the secret. Put the lord's
    # titles under such a law, refresh, and read the role back.
    from db import death_engine as _de
    check("vii: the engine knows this child as a SECRET lover's child",
          _de.is_secret_lover_child(m.conn, cid))
    _tids = [r[0] for r in rows("MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                                "RETURN t.id ORDER BY t.id", {"p": pid})]
    check("vii: the lord holds a title to test the role on", bool(_tids))
    for _law in ("Agnatic-Cognatic Primogeniture (concubine-born inherit)",
                 "Agnatic Primogeniture (concubine-born inherit)"):
        for _tid in _tids:
            m.conn.execute("MATCH (t:TitleNode {id: $t}) SET t.succession_law = $l",
                           {"t": _tid, "l": _law})
            _de.refresh_heirs(m.conn, _tid)
        _role = rows("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
        check(f"vii: under '{_law}' the secret child is never dealt the Heir role",
              "Heir" not in (_role[0][0] or []), repr(_role))
    # indistinguishable from a family child: the same web of regard
    legit = [r for r in rows(
        "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(c:Character) "
        "RETURN c.id, coalesce(c.birth_status, 'legitimate'), coalesce(c.is_dead, false)",
        {"p": pid}) if r[0] != cid and r[1] == "legitimate" and not r[2]]
    out_n = len(rows("MATCH (c:Character {id: $c})-[:OPINION_OF]->(o:Character) RETURN o.id",
                     {"c": cid}))
    in_n = len(rows("MATCH (o:Character)-[:OPINION_OF]->(c:Character {id: $c}) RETURN o.id",
                    {"c": cid}))
    check("i: it holds opinions and is held in them (the matrices ran for it)",
          out_n > 0 and in_n > 0, f"out={out_n} in={in_n}")
    if legit:
        lo = len(rows("MATCH (c:Character {id: $c})-[:OPINION_OF]->(o:Character) RETURN o.id",
                      {"c": legit[0][0]}))
        li = len(rows("MATCH (o:Character)-[:OPINION_OF]->(c:Character {id: $c}) RETURN o.id",
                      {"c": legit[0][0]}))
        check("i: ...exactly as many as the lord's trueborn child",
              (out_n, in_n) == (lo, li), f"bastard {(out_n, in_n)} vs trueborn {(lo, li)}")
    met = {r[0] for r in rows("MATCH (p:Character {id: $id})-[:HAS_MET]-(k:Character) "
                              "RETURN DISTINCT k.id", {"id": pid})}
    if not is_infant(age):
        check("i: the lord has MET the child", cid in met)
    else:
        print(f"  (the child is {age}, an infant: no acquaintance to check)")
    loc = rows("MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
               {"c": cid})
    check("i: the child has a roof", len(loc) >= 1)

    # (ii)/(iii) the secret, IN ADDITION
    prow = rows("MATCH (c:Character {id: $id}) RETURN c.hidden_traits", {"id": pid})[0]
    lrow = rows("MATCH (c:Character {id: $id}) RETURN c.hidden_traits",
                {"id": lover_id})[0]
    # the secrets are Deeds now (db/deeds.py): the entries ride in slot [1]
    prow = (prow[0], ss.read(m.conn, pid))
    lrow = (lrow[0], ss.read(m.conn, lover_id))
    check("iii: the lord keeps his chosen Incestuous AND takes Secret Child",
          "Incestuous" in (prow[0] or []) and "Secret Child" in (prow[0] or []),
          repr(prow[0]))
    check("ii: the lover takes the Secret Child token", "Secret Child" in (lrow[0] or []),
          repr(lrow[0]))
    pe_ = ss.of_kind(prow[1], "Secret Child")
    le_ = ss.of_kind(lrow[1], "Secret Child")
    check("ii: the lord's entry is 'with' the lover", len(pe_) == 1 and pe_[0]["with"] == lover_id,
          repr(prow[1]))
    check("ii: the lover's entry is 'with' the lord", len(le_) == 1 and le_[0]["with"] == pid,
          repr(lrow[1]))
    check("ii: the fallback sentence names the child and the other parent",
          pe_ and cname in pe_[0]["text"] and lover_name in pe_[0]["text"]
          and le_ and cname in le_[0]["text"] and pname in le_[0]["text"],
          repr((pe_, le_)))
    # The incest partner is whichever KIN soul the dice dealt him: with both
    # parents alive the mother is a legitimate candidate as well as a sister
    # (assign_secret_partners' shortlist takes anyone within ten points of the
    # best), so asserting "a sister" was true about two forges in three. What
    # "in addition, never instead" promises is that the soul who holds the
    # Incestuous trait beside him is still his lover, and is still his kin.
    kin = {r[0] for r in rows(
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) RETURN p.id",
        {"id": pid})}
    kin |= {r[0] for r in rows(
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}), "
        "(p)-[:IS_PARENT_OF]->(s:Character) WHERE s.id <> $id RETURN DISTINCT s.id",
        {"id": pid})}
    # Only his KIN count: the world also deals Incestuous to other souls of its
    # own (and the opening hook can mint a stranger who carries one).
    holders = [r[0] for r in rows(
        "MATCH (a:Character) WHERE a.id <> $p AND 'Incestuous' IN a.hidden_traits "
        "RETURN a.id", {"p": pid}) if r[0] in kin]
    lovers = {r[0] for r in rows(
        "MATCH (a:Character)-[:IS_LOVER]->(b:Character {id: $p}) RETURN a.id", {"p": pid})}
    check("iii: the incest partner (his kin) still stands at the far end of his secret",
          len(holders) == 1 and holders[0] in lovers,
          repr((holders, sorted(lovers))))

    # (iv) E10 through main's lazy door: re-enrich the lover on the booted world
    from db.generator import generate_character
    mock = generate_character(lover_name, 30, "Female", current_date=datetime.date(1066, 1, 1))
    mock.hidden_traits = list(lrow[0] or [])
    mock.physique = mock.physique or ""
    ctx = {"cid": lover_id, "mock": mock, "game_date": datetime.date(1066, 1, 1),
           "roles": [], "age": 30, "name": lover_name}
    try:
        m._ondemand_write(m.conn, ctx, {"secret": "I have sold my late husband's ring.",
                                        "goals": ["a", "b", "c"]})
        after = ss.read(m.conn, lover_id)
        check("iv/E10: main's lazy enrichment write keeps the lover's Secret Child entry",
              len(after) == 2 and after[0]["text"] == "I have sold my late husband's ring."
              and after[1]["kind"] == "Secret Child" and after[1]["with"] == pid, repr(after))
        check("iv/E10: ...and its own kind is never 'Secret Child'",
              after and after[0]["kind"] != "Secret Child", repr(after[:1]))
        ht = rows("MATCH (c:Character {id: $id}) RETURN c.hidden_traits", {"id": lover_id})[0][0]
        check("iv: the lazy write keeps the Secret Child trait", "Secret Child" in (ht or []))
    except Exception as exc:
        check("iv/E10: main's lazy enrichment write ran", False, repr(exc))
    # the dossier row
    rows_ = player_api._soul_rows(pid, pid, lambda k: True)
    ht_row = next((r for r in rows_ if r["key"] == "hidden_trait"), None)
    check("the dossier's 'What they keep from the world' lists Secret Child",
          ht_row is not None and "Secret Child" in ht_row["text"], repr(ht_row))

    # The DEV x-ray carries each soul's private TYPE (db/taste.py; user,
    # 2026-09-30: "please add it"). Runs last: it blanks a sheet.
    try:
        tl = player_api.character_debug_dump(lover_id).get("taste") or {}
        ax = tl.get("axes") or []
        # The x-ray omits 'bust' for a soul not drawn to women (player_api
        # _debug_taste, user 2026-10-19), so the lover's sheet shows 3 axes, or
        # 2 when her id drew bust and she is drawn to men alone. Which lover the
        # forge deals is a dice fall, so work the expected count out from her.
        from types import SimpleNamespace
        from db import taste as _taste
        from db.household_generator import _relation_shim
        from db.lovers import is_sexuality_compatible
        _me = _relation_shim(m.conn, lover_id)
        _drawn = [a_ for a_, _w, _s in _taste.taste_sheet(lover_id)["axes"]]
        n_ax = 3 - (1 if "bust" in _drawn and not is_sexuality_compatible(
            _me, SimpleNamespace(gender="Female")) else 0)
        check("dump: the lover's dump carries her type — ranked axes with a human value",
              len(ax) == n_ax and [a["rank"] for a in ax] == list(range(1, n_ax + 1))
              and all(a["prefers"] for a in ax) and isinstance(tl.get("age_offset"), int)
              and isinstance(tl.get("fit_to_player"), int), repr(tl))
        tp = player_api.character_debug_dump(pid).get("taste") or {}
        # (bug inbox 10-21) the lord has no rolled type: his wizard Tastes
        # steered the forge; the dump says so instead of showing a sheet.
        check("dump: the lord's own dump says he has no rolled type, and no fit to himself",
              tp.get("player") is True and not tp.get("axes")
              and tp.get("fit_to_player") is None, repr(tp))
        m.conn.execute("MATCH (c:Character {id: $id}) SET c.physique = ''", {"id": lover_id})
        m.conn.execute("MATCH (c:Character {id: $id}) SET c.physique = ''", {"id": pid})
        tb = player_api.character_debug_dump(lover_id).get("taste") or {}
        check("dump: a soul with no physique (and a lord with none) still dumps her type",
              len(tb.get("axes") or []) == n_ax and tb.get("fit_to_player") is not None,
              repr(tb))
    except Exception as exc:
        check("dump: character_debug_dump ran with the taste block", False, repr(exc))


def main():
    root = _scratch_root()
    print(f"forging three worlds in {root}, one at a time ...")
    # One forge at a time (AFK-1129): three concurrent forges inside one probe
    # worker, times -j 8, starved each other into reds under the suite's load.
    # The first forge still overlaps the in-memory checks below.
    forges = [(SECRET_PARAMS, "secret_world", None),
              (PUBLIC_PARAMS, "public_world", None),
              (SERVANT_PARAMS, "servant_world", 1.0)]
    jobs = [start_forge(forges[0][0], forges[0][1], root, servant_chance=forges[0][2])]

    from db import population_engine as pe
    from db import lover_child as lc
    check_rolls(lc)
    check_ineligible(pe, lc)
    check_spacing(pe, lc)
    check_heirs()
    check_secret_in_addition(pe, lc)
    check_harmoniser_idempotent(pe)
    check_d9()
    check_sterile(pe, lc)
    check_tastes_gate(pe, lc)
    check_incest_parent(pe, lc)
    check_servant(pe, lc)

    results = [finish_forge(jobs[0])]
    for params, name, chance in forges[1:]:
        jobs.append(start_forge(params, name, root, servant_chance=chance))
        results.append(finish_forge(jobs[-1]))
    (ok_s, _), (ok_p, _), (ok_v, out_v) = results
    if ok_p:
        check_public_world(jobs[1]["dir"])
    if ok_v:
        check_servant_world(jobs[2]["dir"], out_v)
    if ok_s:
        check_secret_world(jobs[0]["dir"])

    print(f"(forged worlds left in {root})")
    print()
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    print(f"{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
