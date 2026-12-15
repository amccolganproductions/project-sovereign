import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import sys
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(line_buffering=True)
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(line_buffering=True)

import csv
import random
import zlib
import re
import os
import shutil
import kuzu
try:
    # The forge runs here in its own process: the same prepared-statement
    # reuse as the server (kuzu 0.11.3 leaks per parameterised execute).
    import kuzu_stmt_cache as _kuzu_stmt_cache
    _kuzu_stmt_cache.install()
except ImportError:
    pass
import datetime
import json
import subprocess
import urllib.request
import tempfile
import threading
import time
import atexit
from openai import OpenAI
from db.generator import generate_character, calculate_opinion, calculate_attraction, calculate_trust, calculate_fear, calculate_esteem, rolled_poles, MockCharacter
# The module itself as well as the names above: set_scandal_rates writes
# module state, so it has to be called ON the module, not imported by value.
from db import generator
from db.ages import ROMANCE_MIN as _ROMANCE_MIN
from db.placeholder_generator import is_idlike_name
from db import secret_store as _secrets
from db import skills as _skills_mod
from db import lover_child as _lover_child
from db.lover_child import SECRET_CHILD as _SECRET_CHILD
from db.map_generator import MapGenerator
from db.schema import init_schema
from db.gen_style import SECRET_DEED_RULE, WORK_AND_SKILLS_RULES
from db.gen_style import (AUTHENTIC_PROSE, DRESS_BY_STATION,
                          EDGE_MEMORY_PARTICULARS, MATURE_CONTENT,
                          MEMORY_PARTICULARS, SECRET_PARTICULARS,
                          MEMORY_OUTCOMES, EDGE_VERDICTS, SELF_VERDICTS,
                          MEMORY_PLACES, MEMORY_OBJECTS, deal_distinct,
                          edge_dealings_of as _edge_dealings_of)
from db import enrich_tier
from db import outfit_store
from db.masked_presence import station_role
from db import world_paths
from db import world_params
from db import kin_ages
from db import physique as _phys_taste
from db import religion_catalog
from db import religion_geography
from db import finance_model
from db.ages import ADULT_AGE, INFANT_AGE, is_infant

llama_process = None

def cleanup():
    global llama_process
    if llama_process:
        print("\nShutting down local llama-server...")
        try:
            if os.name == "nt":   # the whole tree: a venv launcher stub leaves its child holding :8080
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(llama_process.pid)],
                               capture_output=True, text=True, timeout=10)
            else:
                llama_process.terminate()
            llama_process.wait(timeout=3)
        except Exception:
            pass
        print("Server shutdown complete.")

atexit.register(cleanup)

def _port_listening(host="127.0.0.1", port=8080, timeout=0.5):
    """True when a process is already listening on host:port."""
    import socket
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _wait_local_health(url="http://127.0.0.1:8080/health", timeout_s=300, proc=None):
    """Poll local llama-server /health bypassing proxy env vars until HTTP 200."""
    import llm_util
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            print("llama-server exited while loading; see llama_server_log.txt")
            return False
        try:
            with llm_util.local_urllib_open(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(1.5)
    return False


def ensure_ai_server():
    """
    Attempts to connect to llama-server on port 8080.
    If it is not running, launches it with CUDA acceleration enabled.
    """
    global llama_process
    import llama_launch
    import llm_util
    # No client retries under the cloud bridge: it retries upstream itself, and a
    # client retry while the first call is still being billed charges twice.
    client = llm_util.local_openai_client(
        base_url="http://127.0.0.1:8080/v1", api_key="not-needed",
        max_retries=0 if llama_launch.api_mode() else 2)
    try:
        # Quick health check (proxy-bypassed via local_openai_client)
        client.models.list()
        print("Detected existing llama-server running on port 8080. Sharing session.")
        return client
    except Exception:
        if _port_listening("127.0.0.1", llama_launch.PORT):
            print("Detected existing llama-server loading on port 8080. Waiting for readiness...")
            _wait_local_health(f"http://127.0.0.1:{llama_launch.PORT}/health", timeout_s=300)
            return client
        print("Llama-server not running. Starting the CUDA-accelerated server...")
        import llama_launch
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ai_dir = os.path.join(base_dir, "ai")
        log_path = os.path.join(base_dir, "llama_server_log.txt")
        # Replay the launch the game server last made (its argv, recorded in
        # worlds/llama_runtime.json) so the headless forge runs the SAME tier,
        # model and flags. With no record, build the leanest ('low') 26B launch
        # from llama_launch -- NEVER the old hardcoded "-ngl 99 -c 16384":
        # on an 8 GB card that filled VRAM and RAM and died (2026-10-09).
        # The weights come from llama_launch too (the SAME files main.py runs;
        # a hardcoded stale quant name here silently broke every headless
        # enrichment -- connection errors -> template souls -- until 2026-07-12).
        # The cache flags live in llama_launch too, so this launch cannot drift
        # from main.py:start_ai_server again (this one only happens headless;
        # in play, gen shares the running game server).
        runtime = llama_launch.read_runtime()
        argv = (runtime or {}).get("argv")
        # A record another provider wrote (a cloud bridge's argv under Local, or
        # the reverse) is not ours to replay. An old record with no tag counts
        # only when it is a llama-server launch and this run is Local.
        _rp, _lp = (runtime or {}).get("provider"), llama_launch.llm_provider()
        if _rp != _lp and not (_rp is None and _lp == "local" and isinstance(argv, list)
                               and argv and "llama-server" in os.path.basename(str(argv[0])).lower()):
            argv = None
        if isinstance(argv, list) and argv and os.path.exists(argv[0]):
            print(f"Replaying the game server's launch ({runtime.get('tier')}, "
                  f"{runtime.get('model')}).")
            server_exe = argv[0]
        else:
            paths = llama_launch.default_paths(base_dir)
            argv, notes = llama_launch.build_argv("low", llama_launch.DEFAULT_MODEL, paths)
            for _n in notes:
                print(_n)
            server_exe = argv[0]

        # Write server logs to llama_server_log.txt for deep diagnostics
        log_file = open(log_path, "w", encoding="utf-8")

        llama_process = subprocess.Popen(
            argv,
            stdout=log_file,
            stderr=log_file,
            cwd=os.path.dirname(server_exe)
        )

        # Wait for the model to load. A cold 26B off a slow disk takes well
        # over the old fixed 20 s, so poll /health (up to 300 s) and give up
        # early if the child dies.
        print("Loading the model (waiting up to 300s)...")
        _wait_local_health(f"http://127.0.0.1:{llama_launch.PORT}/health", timeout_s=300, proc=llama_process)
        return client


from db.world_start import START_DATE  # the one start date (a leaf module, read by hot paths)

# Births from one womb sit at least this far apart (a pregnancy takes ~10
# months) — unless the twin roll lands, and two share a single birth day.
BIRTH_GAP_DAYS = 300
TWIN_CHANCE = 0.02

# How a custom-family parent who does not "live" met their end — stamped into
# death_cause at injection, worded like the death engine's own causes.
GEN_DEATH_CAUSES = [
    "a winter fever", "the bloody flux", "a wasting sickness",
    "a fall from horseback", "a hunting mishap", "an old wound gone bad",
]

class Realm:
    def __init__(self):
        self.characters = []
        self.titles = []
        self.religions = [dict(r) for r in world_params.RELIGIONS]
        # THE REALM'S OWN FAITH, and the default for anyone added without
        # one. Set by generate_realm the moment the liege's faith is rolled.
        self.default_religion_id = None
        # The lord's forge-time tastes (appearance M5; physique.normalise_tastes).
        # Empty = blank = today's lover picks exactly.
        self.player_tastes = {}

    def add(self, char, role=None, relation=None, relative_to=None):
        if role:
            char.roles.append(role)
        # A SOUL WITH NO FAITH TAKES THE REALM'S, NOT ROME'S.
        #
        # This line read `char.religion_id = "rel_catholic"` under a comment
        # saying "for now" — so every character who reached `add` without an
        # explicit faith was made Catholic no matter what the world was. In a
        # Norse or Tengrist realm that quietly seeded Catholics through the
        # cast, and their enrichment then wrote them Catholic secrets and
        # Catholic memories that were, from the guard's point of view,
        # entirely legitimate: it was their own faith. Part of why "it keeps
        # happening" was that some of it was never a model error at all.
        if not char.religion_id:
            char.religion_id = self.default_religion_id or "rel_catholic"

        self.characters.append({
            "char": char,
            "role": role,
            "relation": relation,
            "relative_to": relative_to
        })
        
    def add_title(self, title_data):
        self.titles.append(title_data)
        
    def get_religion(self, rel_id):
        return next((r for r in self.religions if r["id"] == rel_id), self.religions[0])

# --- Sibling trait inheritance (wizard-picked looks/build/wits run in blood) --
SIBLING_INHERIT_CHANCE = 0.50
# Mutually-exclusive groups, mirroring db/traits.json — adding one member evicts
# its rivals so a sibling never ends up Strong AND Frail, or Genius AND Imbecile.
_PHYS_GROUPS = [
    ["Beautiful/Handsome", "Comely", "Homely", "Hideous"],
    ["Strong", "Frail"],
]
_INTEL_GROUP = ["Genius", "Intelligent", "Unintelligent", "Imbecile"]
_INDEP_PHYS = {"Albino", "Blind", "Clubfooted", "Dwarf", "Giant",
               "Hunchbacked", "Lisping", "Stuttering"}


def _sibling_inherit(sib, gender, age, inherit_traits, rng):
    """Each physical or intelligence trait the LORD deliberately chose in the
    wizard has a 50% chance to surface in a sibling too — blood tells. A physical
    trait lands in physical_traits, the intelligence axis in visible_traits;
    adding a group member first evicts any rival the sibling rolled. If a
    body-shaping trait changed, the physique sheet is re-rolled so the beefcake
    is actually built like one."""
    if not inherit_traits:
        return
    body_changed = False
    for trait in inherit_traits:
        if rng.random() >= SIBLING_INHERIT_CHANCE:
            continue
        group = next((g for g in _PHYS_GROUPS if trait in g), None)
        if group is not None:
            for member in group:
                if member != trait and member in sib.physical_traits:
                    sib.physical_traits.remove(member)
            if trait not in sib.physical_traits:
                sib.physical_traits.append(trait)
            body_changed = True
        elif trait in _INTEL_GROUP:
            vis = list(sib.visible_traits or [])
            evicted = False
            for member in _INTEL_GROUP:
                if member != trait and member in vis:
                    vis.remove(member)
                    evicted = True
            if trait not in vis:
                # Never a fifth trait: with no rival intel pole to make room,
                # drop one existing visible trait first (rng drawn ONLY here).
                from db.generator import trait_axes_for
                if not evicted and vis and len(vis) >= trait_axes_for(age):
                    vis.pop(int(rng.random() * len(vis)) % len(vis))
                vis.append(trait)
            sib.visible_traits = vis
        elif trait in _INDEP_PHYS:
            if trait not in sib.physical_traits:
                sib.physical_traits.append(trait)
            body_changed = True
    if body_changed:
        from db.physique import roll_physique
        sib.physique = json.dumps(roll_physique(sib.id, gender, age, sib.physical_traits, visible_traits=sib.visible_traits))
        # A VAMPIRE SIBLING stays one (generator.forge_vampire): the blood's
        # Frail cannot unmake its Strong, and the re-rolled sheet is its
        # ageless one again. A no-op for every mortal.
        from db.generator import forge_vampire
        forge_vampire(sib, age, gender)


def generate_family(realm, anchor, is_liege_family=False, preset="random", marital_status=None,
                    custom=None, spouse_custom=None, inherit_traits=None, household=None,
                    prefix=None, child_cap=None, tastes=None):
    """
    Family around an anchor character. `preset` (a world_params.FAMILY_PRESETS
    id) shapes parents/siblings/children; `marital_status` governs the spouse.
    The defaults reproduce the historical random rolls exactly.

    preset == "custom" hands the wizard full control via `custom`
    ({father, mother, brothers, sisters, children}) — those counts are the
    player's explicit choice and are ABSOLUTE (even an unwed ruler may have
    acknowledged children); only the spouse still follows marital status.
    """
    # `prefix` names the placeholder souls until the naming pass gives them
    # real ones. A courtier's household passes its own ("Court Steward's").
    prefix = prefix or ("Liege's" if is_liege_family else "Player's")

    # ---- resolve preset + marital status into a family shape up front ----
    # sibling_genders: None = coin-flip per sibling (historical behaviour).
    is_custom = preset == "custom" and custom is not None
    dead_father = dead_mother = False
    if is_custom:
        # The wizard's chips read "Father lives / Mother lives" — unchecked
        # means DEAD, not never-born. The parent is generated anyway (siblings
        # and twins hang their IS_PARENT_OF lineage off the parent nodes; with
        # no nodes the kin edges could not be written and a chosen sister
        # walked the court as a stranger) and stamped dead-before-start at
        # injection. Dead souls are skipped by the court/bond/memory/
        # enrichment passes and never walk the world.
        dead_father = not bool(custom.get("father", True))
        dead_mother = not bool(custom.get("mother", True))
        make_father = make_mother = True
        sibling_genders = ["Male"] * int(custom.get("brothers", 0)) + \
                          ["Female"] * int(custom.get("sisters", 0))
        num_siblings = len(sibling_genders)
        num_children = int(custom.get("children", 0))
    else:
        make_father = make_mother = preset != "orphan"
        sibling_genders = None
        if preset == "orphan":
            num_siblings = 0
        elif preset == "large_family":
            num_siblings = 3
        else:
            num_siblings = random.randint(0, 3)
        num_children = random.randint(0, 4) if anchor.age >= _ROMANCE_MIN else 0
        if preset == "large_family" and anchor.age >= _ROMANCE_MIN:
            num_children = random.randint(3, 4)
        if child_cap is not None:
            # A hired courtier brings a household, not a dynasty: the cap
            # holds the forge's soul count (and its portrait bill) down.
            # It is applied BEFORE the spouse roll below, which reads
            # num_children.
            num_children = min(num_children, max(0, int(child_cap)))

    widow_spouse = False
    _buried_coparent = False
    if marital_status is None:
        # Historical behaviour: spouse odds depend on children and age.
        has_spouse = False
        if num_children > 0:
            has_spouse = random.random() < 0.90
            # BF 12-02 (player: "He doesn't have a mother?"): the one-in-ten
            # miss left the children with no co-parent at all. The draw stays
            # (the forge's rng stream must not shift); a miss now means the
            # co-parent is BURIED (the widow path, 3b below), never absent.
            _buried_coparent = not has_spouse
        elif anchor.age >= 18:
            prob = 0.50 if anchor.age <= 25 else 0.75
            has_spouse = random.random() < prob
        # ...and one in five of the older married have BURIED that spouse.
        # An old steward should be a widower with grown children, not a
        # lifelong bachelor. Never for a wizard-chosen consort: the player
        # named her, and the forge does not bury the lord's own word.
        if (has_spouse and anchor.age >= 40 and not spouse_custom
                and random.random() < 0.20):
            widow_spouse = True
        if _buried_coparent:
            # After the 0.20 roll, so that roll's draw is unchanged too.
            has_spouse = True
            widow_spouse = True
    elif marital_status == "married":
        has_spouse = True
    else:
        # single or widowed: no living spouse; the unwed have no heirs —
        # unless the custom builder explicitly says otherwise.
        has_spouse = False
        if marital_status == "single" and not is_custom:
            num_children = 0

    if preset == "widowed_with_heir":
        has_spouse = False
        num_children = max(1, num_children)

    # ---- kin ages (2026-09-28): the ages the wizard's custom builder chose ----
    # None = fate rolls it, exactly as before. Only the custom path reads them;
    # every other family (any other preset, the liege's, a courtier's) sees an
    # all-None list and nothing below changes for it. world_params.validate()
    # has already held every chosen age to the kin-age law (db/kin_ages.py), so
    # the forge honours them to the year; the parse here is only defensive.
    def _kin_age(v):
        ok, a = kin_ages.parse_age(v)
        return a if ok else None

    def _kin_ages(src, key, n):
        raw = (src or {}).get(key)
        if not isinstance(raw, (list, tuple)):
            raw = []
        out = [_kin_age(v) for v in list(raw)[:n]]
        return out + [None] * (n - len(out))

    if is_custom:
        chosen_father_age = _kin_age(custom.get("father_age"))
        chosen_mother_age = _kin_age(custom.get("mother_age"))
        # One per sibling, in sibling_genders order: the brothers, then the
        # sisters.
        chosen_sib_ages = (_kin_ages(custom, "brother_ages", int(custom.get("brothers", 0)))
                           + _kin_ages(custom, "sister_ages", int(custom.get("sisters", 0))))
        chosen_child_ages = _kin_ages(custom, "child_ages", num_children)
        # WHO EACH CHILD IS BY (the wizard book, 2026-09-29): None = fate
        # (`_pick_coparent`, exactly as before), "spouse" | "wife:K" |
        # "concubine:K" = that woman (a female lord's "spouse" = her
        # husband), "lover" = the lover's child, which B2 (db/lover_child.py)
        # adds after the naming pass — the forge here does not mint it.
        # validate() held every name to the law (kin_ages R8-R10); R9: a
        # fate-parent child who shares a chosen age with a named one joins
        # the named one's birth, so it takes her too.
        _raw_parents = (custom or {}).get("child_parents")
        if not isinstance(_raw_parents, (list, tuple)):
            _raw_parents = []
        chosen_child_parents = [kin_ages.parse_parent(v)[1]
                                for v in list(_raw_parents)[:num_children]]
        chosen_child_parents += [None] * (num_children - len(chosen_child_parents))
        chosen_child_parents, _ = kin_ages.effective_parents(chosen_child_ages,
                                                             chosen_child_parents)
    else:
        chosen_father_age = chosen_mother_age = None
        chosen_sib_ages = [None] * num_siblings
        chosen_child_ages = [None] * num_children
        chosen_child_parents = [None] * num_children
    # A named woman (or a female lord's named husband) whose age is RANDOM is
    # fitted to the children named hers (R8 / E2 / E3): the key's chosen
    # child ages, and whether a fate-age child names her too. Empty for every
    # family but a custom one that names a parent, so `_fit_named` below is a
    # no-op — and it draws nothing, so every later roll stays where it was.
    _named_need = {}
    for _i, _w in enumerate(chosen_child_parents):
        if _w is None or _w == kin_ages.LOVER:
            continue
        _need = _named_need.setdefault(_w, [[], False])
        if chosen_child_ages[_i] is not None:
            _need[0].append(chosen_child_ages[_i])
        else:
            _need[1] = True

    def _fit_named(key, age):
        """A Random-age named parent's age, fitted to her children: a woman to
        clamp(rolled, max(C)+16, min(C)+45) — and no older than the lord+29
        when a fate-age child is hers, so some age fits it — a female lord's
        husband to at least max(C)+16 (and P-29 for a fate-age child); always
        within the consort's 16..70."""
        need = _named_need.get(key)
        if need is None:
            return age
        cs, fate_kid = need
        if anchor.gender == "Female":
            lo = max([c + kin_ages.BEAR_MIN for c in cs]
                     + ([anchor.age - kin_ages.MAX_BROOD_SPREAD] if fate_kid else [])
                     + [kin_ages.CONSORT_MIN])
            fitted = max(age, lo)
        else:
            lo = (max(cs) + kin_ages.BEAR_MIN) if cs else kin_ages.CONSORT_MIN
            hi = (min(cs) + kin_ages.BEAR_MAX) if cs else kin_ages.CONSORT_MAX
            if fate_kid:
                hi = min(hi, anchor.age + kin_ages.MAX_BROOD_SPREAD)
            fitted = min(max(age, lo), hi)
        return max(kin_ages.CONSORT_MIN, min(kin_ages.CONSORT_MAX, fitted))
    # THE LORD'S TASTES (appearance M5) — his own family only: run_pipeline
    # passes `tastes` for the player alone. A consort the forge GENERATES for
    # him is drawn inside his age window unless the wizard chose her age (kin
    # ages win), and takes his preferred body type and hair as PICKS
    # (physique.apply_picks: her traits still outrank — an Albino keeps white
    # hair). Every draw here is from a stream of its own, never the global
    # rng, so the rest of the forge rolls exactly as it would have; blank
    # tastes change nothing at all.
    _taste_window = _phys_taste.taste_age_range(tastes) if tastes else None
    # A wife bears the house's children, and kin ages the wizard CHOSE for
    # those children were validated against a wife of about his age — so when
    # any child's age was chosen, the wives keep their rolled ages (kin ages
    # win). Concubines bear no forge children and still take the window.
    _kin_children_chosen = bool(is_custom and any(a is not None for a in chosen_child_ages))

    def _taste_age(rolled_age, slot):
        """A consort's age inside the tastes' window: the rolled age when it
        already sits there, else a draw from her own seeded stream."""
        if not _taste_window:
            return rolled_age
        if _kin_children_chosen and not slot.startswith("concubine"):
            return rolled_age
        lo, hi = _taste_window
        if lo <= rolled_age <= hi:
            return rolled_age
        hi = min(hi, max(lo, 60))    # an open-ended window still wants a wife
        return random.Random(f"taste-age:{anchor.id}:{slot}").randint(lo, hi)

    def _taste_shape(soul):
        """His preferred body type and hair on a generated consort's sheet."""
        picks = _phys_taste.taste_picks(tastes, soul.id) if tastes else {}
        sheet = _phys_taste.get_physique(getattr(soul, "physique", "") or "")
        if not picks or sheet is None:
            return
        refused = _phys_taste.apply_picks(sheet, picks, soul.gender, soul.age,
                                          list(soul.physical_traits or []), cid=soul.id)
        for _f, _v, _why in refused:
            print(f"      * taste {_f}={_v} not given to {soul.name}: {_why}")
        # His taste, not her choice: it sets no pick window over her kin or
        # his children (physique._pick_windows).
        sheet[_phys_taste.TASTE_DEALT_KEY] = True
        soul.physique = json.dumps(sheet)

    # The wizard's chosen twin (read here, used in 2b): its birth is reserved
    # from the random twin roll below so no path makes quadruplets.
    _twin_pick = str((custom or {}).get("twin") or "none") if is_custom else "none"

    # THE BROOD: the anchor and every CHOSEN sibling age. The random parents
    # are rolled against its span so a chosen older sister has a mother who
    # could have borne her. With no chosen siblings maxB == minB == the
    # anchor's age, and the two rolls below are exactly the historical ones.
    _brood = [anchor.age] + [a for a in chosen_sib_ages if a is not None]
    _maxB, _minB = max(_brood), min(_brood)

    # 1. Parents (ages synthesized even when absent — siblings need them)
    father_age = _maxB + random.randint(_ROMANCE_MIN, 45)
    # THE MOTHER IS NOT ROLLED LIKE THE FATHER (2026-09-22). She took the
    # father's flat 16..45, so a lord of eighteen had a mother of sixty-three
    # one time in six, and the sibling window below — bounded by HER age —
    # dragged every sister up with her (Fenwickmoor: two sisters born 18 and
    # 21 years before the anchor). A woman bore at 17..38 and mostly at the
    # young end of that; one draw, skewed young, so the sequence of rolls
    # after this one is unchanged.
    mother_age = _maxB + _ROMANCE_MIN + int(22 * (random.random() ** 1.6))
    # ...and no younger than a woman who bore the ELDEST of the brood by 45
    # (kin ages). R4 in db/kin_ages.py keeps the brood's span within 29 years
    # when no mother is chosen, so this never pushes her below maxB + 16. With
    # no chosen siblings the cap (anchor + 45) is above every roll: a no-op.
    mother_age = min(mother_age, _minB + 45)
    # A CHOSEN parent age wins. The roll above is still drawn, so a chosen
    # parent leaves every later roll in the family where it was.
    if chosen_father_age is not None:
        father_age = chosen_father_age
    if chosen_mother_age is not None:
        mother_age = chosen_mother_age
    if make_father:
        father = generate_character(f"{prefix} Father", father_age, "Male", None, is_noble=anchor.is_noble, current_date=START_DATE)
        father.religion_id = anchor.religion_id
        realm.add(father, relation="Father", relative_to=anchor)
    if make_mother:
        mother = generate_character(f"{prefix} Mother", mother_age, "Female", None, is_noble=anchor.is_noble, current_date=START_DATE)
        mother.religion_id = anchor.religion_id
        realm.add(mother, relation="Mother", relative_to=anchor)

    extra_wives = []
    if has_spouse:
        # Further wives past the first (religion M7). The count is the
        # wizard's household step, clamped by the ANCHOR'S OWN doctrine —
        # every doctrine consumer gates on the soul's faith, never the
        # realm's. Read before the consort (it draws nothing): a Random
        # consort is fitted to the children no chosen-age wife could bear.
        wives_max = {"monogamy": 1, "polygyny_4": 4, "polygyny_unlimited": 8}.get(
            religion_catalog.doctrine(anchor.religion_id, "marriage_type",
                                      "monogamy"), 1)
        extra = int((household or {}).get("extra_wives", 0) or 0)
        extra = max(0, min(extra, wives_max - 1))
        # The wizard may name each further wife's age (kin ages); None = rolled.
        chosen_wife_ages = _kin_ages(household, "wife_ages", extra)

        spouse_age = anchor.age + random.randint(-5, 5)
        spouse_age = max(__import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN, spouse_age) # marriage minimum (db/ages.ROMANCE_MIN)
        if spouse_custom and spouse_custom.get("age"):
            spouse_age = int(spouse_custom["age"])
        else:
            spouse_age = _taste_age(spouse_age, "spouse")  # kin ages win (above)
            # E2 (2026-09-30): the wizard's consort age now starts on FATE, so
            # null reaches here for any untouched consort. In a custom family
            # she (he, for a female lord) is also fitted to the fate-parent
            # children only she could have borne (kin_ages R5 files them under
            # her Random-age span). Draws nothing.
            if is_custom:
                _unborne = kin_ages.unborne_for_random_consort(
                    anchor.gender, None, chosen_wife_ages, chosen_child_ages,
                    chosen_child_parents)
                if _unborne:
                    _named_need.setdefault(kin_ages.SPOUSE, [[], False])[0].extend(_unborne)
            # E2: an unset consort age is RANDOM — fitted to the children
            # named hers (his, for a female lord: E3). A no-op otherwise.
            spouse_age = _fit_named(kin_ages.SPOUSE, spouse_age)
        spouse_gender = "Female" if anchor.gender == "Male" else "Male"
        spouse = generate_character(f"{prefix} Spouse", spouse_age, spouse_gender, None, is_noble=anchor.is_noble, current_date=START_DATE)
        spouse.religion_id = anchor.religion_id
        if spouse_custom and spouse_custom.get("first_name"):
            # The naming pass keeps a preset first name and only supplies the
            # dynasty — a chosen consort marries into the house by name.
            spouse.preset_first_name = spouse_custom["first_name"]
        _taste_shape(spouse)
        realm.add(spouse, relation="Spouse", relative_to=anchor)

        # The further wives (`extra`, `chosen_wife_ages`: read above). Fate
        # names these women and rolls their ages: only the first consort may
        # be chosen in the wizard. (Since 2026-09-28 the household step may
        # fix each one's AGE — `household.wife_ages`.)
        for i in range(extra):
            w_age = max(_ROMANCE_MIN, anchor.age + random.randint(-5, 5))
            if chosen_wife_ages[i] is not None:
                w_age = chosen_wife_ages[i]  # rolled first: later draws stay put
            else:
                w_age = _taste_age(w_age, f"wife{i+2}")
                w_age = _fit_named(f"wife:{i+1}", w_age)  # R8: fitted to her children
            w = generate_character(f"{prefix} Spouse {i+2}", w_age, spouse_gender,
                                   None, is_noble=anchor.is_noble,
                                   current_date=START_DATE)
            w.religion_id = anchor.religion_id
            _taste_shape(w)
            # The injection loop writes MARRIED_TO both ways for every
            # "Spouse" entry — a second wife needs nothing more.
            realm.add(w, relation="Spouse", relative_to=anchor)
            extra_wives.append(w)
        
    # WHO ELSE FATHERED OR BORE THIS HOUSE'S CHILDREN (2026-09-02). A gen
    # child used to hang off the anchor alone; in Earth 8 the lord's consort
    # held ZERO IS_PARENT_OF edges to his own daughter, and the girl read as
    # motherless in every lineage walk. A male anchor's children are shared
    # out among his wives; a female anchor's are her husband's.
    coparents = []
    if has_spouse:
        coparents = [spouse] if anchor.gender == "Female" else [spouse] + extra_wives

    def _pick_coparent(child_age, i):
        """The wife who bore this child (or the husband who sired it).

        Round-robin from `i` so the later wives get children of their own
        instead of the first bearing the lot, and only a wife whose own
        fertile window contains the child's birth qualifies. None fits (an
        acknowledged child older than any wife could have borne) -> one
        parent, exactly as before."""
        if not coparents:
            return None
        if anchor.gender == "Female":
            # A husband too young to have sired this child (a chosen kin age
            # can put her eldest before he was sixteen) is not its father: one
            # parent, as below. Custom families only — every other family
            # keeps the historical pairing exactly.
            if is_custom and coparents[0].age - _ROMANCE_MIN < child_age:
                return None
            return coparents[0]
        n = len(coparents)
        for k in range(n):
            cand = coparents[(i + k) % n]
            if cand.age - _ROMANCE_MIN >= child_age >= max(0, cand.age - 45):
                return cand
        return None

    # THE NAMED PARENT (the wizard book): the soul a `chosen_child_parents`
    # entry names, or None (fate, or a woman who was never minted — then
    # `_pick_coparent` decides, as for any fate-parent child). A female
    # lord's named husband is honoured whatever D5 would say: validate()
    # held his known age to the child (E3) and `_fit_named` fitted a Random
    # one. The concubines are filled in by `_mint_concubines` below.
    concubines = []

    def _named_soul(key):
        if not key or key == kin_ages.LOVER:
            return None
        if key == kin_ages.SPOUSE:
            return spouse if has_spouse else None
        kind, k = kin_ages.split_parent(key)
        pool = extra_wives if kind == "wife" else concubines
        return pool[k - 1] if 1 <= k <= len(pool) else None

    def _mint_concubines():
        """4. Concubines — where the anchor's faith keeps them (religion M7).
        The count is the wizard's household step for ANY preset; the custom
        builder's own field is still read for a legacy draft that carries it.
        validate() has already gated both against the cap. Called ONCE: at
        step 4 below (every family, the historical order) or — only when a
        child names a concubine — before the children."""
        if household and "concubines" in household:
            _n_conc = int(household.get("concubines") or 0)
        elif is_custom:
            _n_conc = int((custom or {}).get("concubines", 0) or 0)
        else:
            _n_conc = 0
        if anchor.age >= _ROMANCE_MIN and _n_conc > 0:
            n_conc = min(_n_conc,
                         int(religion_catalog.doctrine(anchor.religion_id,
                                                       "concubine_cap", 0)))
            # The wizard may name each concubine's age (kin ages); None = rolled.
            chosen_conc_ages = _kin_ages(household, "concubine_ages", max(0, n_conc))
            for i in range(max(0, n_conc)):
                k_age = max(_ROMANCE_MIN, anchor.age + random.randint(-10, 2))
                if chosen_conc_ages[i] is not None:
                    k_age = chosen_conc_ages[i]  # rolled first: later draws stay put
                else:
                    k_age = _taste_age(k_age, f"concubine{i+1}")
                    # R8: a Random-age concubine a child names is fitted to it.
                    k_age = _fit_named(f"concubine:{i+1}", k_age)
                k_gender = "Female" if anchor.gender == "Male" else "Male"
                conc = generate_character(f"{prefix} Concubine {i+1}", k_age,
                                          k_gender, None, is_noble=False,
                                          current_date=START_DATE)
                conc.religion_id = anchor.religion_id
                _taste_shape(conc)
                # She wears her station. Minted with no role at all, every reader
                # that asks `station_role` what she IS was answered "servant" —
                # the runtime mint in generate_rulers already carries the role.
                # ...and 'Resident' before it, as generate_rulers mints every
                # lord's concubine (add takes ONE role, so the wizard's was
                # the realm's only concubine without it).
                conc.roles.append("Resident")
                realm.add(conc, role="Concubine", relation="Concubine",
                          relative_to=anchor)
                concubines.append(conc)

    # One womb bears one child at a time: every birth from the same mother
    # must sit at least ~10 months from her others — except twins, a rare
    # deliberate roll that shares a birth day outright.
    def _age_on_start(dob):
        return START_DATE.year - dob.year - (
            (START_DATE.month, START_DATE.day) < (dob.month, dob.day))

    def _ann(age):
        try:
            return START_DATE.replace(year=START_DATE.year - age)
        except ValueError:  # 29 Feb in a non-leap year
            return START_DATE.replace(year=START_DATE.year - age, day=28)

    def _spaced_dob(min_age, max_age, births, required=False):
        """A dob within the age window, BIRTH_GAP_DAYS clear of this womb's
        other births — or None when the window is too crowded for another.

        `required` marks an EXPLICIT, wizard-chosen birth whose count is
        ABSOLUTE (custom siblings/children). Such a birth is never silently
        dropped: the spacing is relaxed step by step, and as a last resort we
        sweep the window for the first free day outright. The game already
        allows same-day twins, so tightly-spaced kin stay biologically in
        keeping — far better than honouring "3 sisters" with none. This
        matters because the window can collapse onto the anchor's OWN birth
        year (e.g. a young father + an old mother pin min≈max≈anchor.age),
        where every strict candidate lands within BIRTH_GAP_DAYS of the
        anchor and the old code dropped the whole request.

        KIN AGES (2026-09-28): a wizard-CHOSEN age is called with
        min_age == max_age and must come out at exactly that age on the start
        date. Every candidate here keeps `_age_on_start(dob)` inside
        [min_age, max_age] — the random tries sit 0..300 days before the
        anniversary, and the required sweep walks the FULL year of each age
        (not only 300 days of it). The sweep now runs at each gap BEFORE the
        gap is relaxed: a real ten-month spacing anywhere in the year beats
        squeezing the birth to 60 days because twelve random tries missed
        it. The last sweep (gap 1: the first day that is not already a
        birthday in this womb) is the old deterministic last resort, and still
        guarantees placement. The non-required path is unchanged."""
        for gap in ((BIRTH_GAP_DAYS, 60, 1) if required else (BIRTH_GAP_DAYS,)):
            for _ in range(12):
                age = random.randint(min_age, max_age)
                cand = _ann(age) - datetime.timedelta(days=random.randint(0, 300))
                if all(abs((cand - b).days) >= gap for b in births):
                    return cand
            if required:
                # Deterministic sweep at this gap, over the whole year of
                # every age in the window — so an explicit count (and an
                # explicit age) is honoured to the letter.
                for age in range(min_age, max_age + 1):
                    ann = _ann(age)
                    for d in range(0, (ann - _ann(age + 1)).days):
                        cand = ann - datetime.timedelta(days=d)
                        if all(abs((cand - b).days) >= gap for b in births):
                            return cand
        return None

    def _mark_twins(a, b):
        """Twins KNOW they are twins: both carry the other's id so enrichment
        writes the twinhood into their bios and memories."""
        a.twin_ids = list(getattr(a, "twin_ids", [])) + [b.id]
        b.twin_ids = list(getattr(b, "twin_ids", [])) + [a.id]

    def _join_birth(soul, dob, births):
        """THE ONE TWIN LAW (kin ages, 2026-09-28): a soul born on `dob` joins
        that birth — `_mark_twins` with EVERY soul already born that day in
        this womb (the anchor included), never with one member only (a third
        twin marked against a single sibling left the triplets not knowing
        each other) — and is recorded in `births`. A dob no one else holds is
        simply a new birth. Siblings, the wizard's twin chip and children all
        come through here. Births from one womb never share a day by
        accident (`_spaced_dob` keeps every other birth at least a day
        apart), so a shared dob IS a shared birth."""
        for d, other in births:
            if d == dob:
                _mark_twins(soul, other)
        births.append((dob, soul))

    def _open_births(births, reserved=None):
        """The (dob, soul) entries a random TWIN_CHANCE roll may join: only a
        birth with fewer than kin_ages.MAX_PER_BIRTH souls (plus any place
        `reserved` holds for a twin still to come), so no path makes
        quadruplets. While no birth is full this is `births` itself — the
        roll picks exactly as it always has."""
        reserved = reserved or {}
        sizes = {}
        for d, _ in births:
            sizes[d] = sizes.get(d, 0) + 1
        return [(d, s) for d, s in births
                if sizes[d] + reserved.get(d, 0) < kin_ages.MAX_PER_BIRTH]

    # 2. Siblings — the mother cannot have borne a child past ~45, so the
    #    youngest sibling is bounded by HER fertile years, not the father's.
    youngest_parent_age = min(father_age, mother_age)
    mother_births = [(anchor.dob, anchor)]
    # The wizard's twin chip (2b, below) will join the anchor's birth after
    # the random siblings: hold its place so a random twin roll cannot fill
    # that birth to three first and make the chip a fourth.
    _twin_reserved = ({anchor.dob: 1} if _twin_pick in ("brother", "sister")
                      else None)

    def _add_sibling(i, dob):
        gender = sibling_genders[i] if sibling_genders else random.choice(["Male", "Female"])
        sib = generate_character(f"{prefix} Sibling {i+1}", _age_on_start(dob), gender, None, is_noble=anchor.is_noble, current_date=START_DATE)
        sib.dob = dob
        _join_birth(sib, dob, mother_births)
        _sibling_inherit(sib, gender, _age_on_start(dob), inherit_traits, random)
        sib.religion_id = anchor.religion_id
        realm.add(sib, relation="Sibling", relative_to=anchor)

    # 2a. CHOSEN sibling ages first (kin ages, custom only), grouped by age and
    #     placed OLDEST first. A group is one birth: every member shares one
    #     dob and is twinned with every other (two = twins, three = triplets;
    #     validate() refused four). A group at the anchor's own age is the
    #     anchor's birth — they are the lord's twins. No TWIN_CHANCE roll for
    #     a chosen sibling: the wizard said exactly when each was born.
    _sib_groups = {}
    for i, a in enumerate(chosen_sib_ages):
        if a is not None:
            _sib_groups.setdefault(a, []).append(i)
    for a in sorted(_sib_groups, reverse=True):
        if a == anchor.age:
            dob = anchor.dob
        else:
            dob = _spaced_dob(a, a, [b for b, _ in mother_births], required=True)
        for i in _sib_groups[a]:
            _add_sibling(i, dob)

    for i in range(num_siblings):
        if chosen_sib_ages[i] is not None:
            continue  # placed above, at the age the wizard chose
        max_sib_age = youngest_parent_age - _ROMANCE_MIN
        min_sib_age = max(0, mother_age - 45)

        if max_sib_age >= 0 and min_sib_age <= max_sib_age:
            dob = None
            if random.random() < TWIN_CHANCE:
                # Twins share one birth — never a birth that already holds
                # three (or will, once the twin chip joins the anchor's).
                _open = _open_births(mother_births, _twin_reserved)
                if _open:
                    dob = random.choice(_open)[0]
            if dob is None:
                dob = _spaced_dob(min_sib_age, max_sib_age,
                                  [b for b, _ in mother_births], required=is_custom)
                if dob is None:
                    continue  # random preset: no room left in the fertile window
            _add_sibling(i, dob)

    # 2b. The wizard's chosen twin: an extra sibling who shared the anchor's
    #     very birth (family_preset == "custom" only). `_twin_pick` is read
    #     up top, before the parents, so its place in the birth is held.
    if _twin_pick in ("brother", "sister"):
        tw_gender = "Male" if _twin_pick == "brother" else "Female"
        tw = generate_character(f"{prefix} Twin", anchor.age, tw_gender, None,
                                is_noble=anchor.is_noble, current_date=START_DATE)
        tw.dob = anchor.dob
        # Twinned with the anchor AND any chosen sibling at the anchor's age.
        _join_birth(tw, anchor.dob, mother_births)
        _sibling_inherit(tw, tw_gender, anchor.age, inherit_traits, random)
        tw.religion_id = anchor.religion_id
        realm.add(tw, relation="Sibling", relative_to=anchor)

    # 2c. The custom builder's dead parents: the lineage above is real — they
    #     lived — but they died before the story begins. The death must fall
    #     AFTER the youngest birth from this womb (the mother survived her
    #     childbed; the father saw his lastborn) and before the start date.
    if dead_father or dead_mother:
        latest_birth = max(b for b, _ in mother_births)
        lo = latest_birth + datetime.timedelta(days=30)
        hi = START_DATE - datetime.timedelta(days=30)
        if lo > hi:
            # A babe born inside the last two months (a chosen kin age of 0
            # makes this common). `lo = hi` used to put the death BEFORE that
            # birth; the death now falls between the birth and the start —
            # at worst on the birth day itself (she died in childbed).
            lo = hi = latest_birth + (START_DATE - latest_birth) // 2
            span = 0
        else:
            span = max(1, (hi - lo).days)
        for par, is_gone in ((father if make_father else None, dead_father),
                             (mother if make_mother else None, dead_mother)):
            if is_gone and par is not None:
                par.gen_dead = True
                par.gen_died_on = lo + datetime.timedelta(days=random.randint(0, span))
                par.gen_death_cause = random.choice(GEN_DEATH_CAUSES)

    # 4 (early). Concubines are minted AFTER the children (step 4 below), so a
    #    child could never name one. ONLY when a child names a concubine (the
    #    custom builder, the wizard book) are they minted HERE, first; every
    #    other family mints them at step 4 in the historical order, so its
    #    rolls do not move (GOLDEN_D9 in kin_ages_probe).
    _conc_first = is_custom and any(
        kin_ages.split_parent(w)[0] == "concubine"
        for w in chosen_child_parents if w)
    if _conc_first:
        _mint_concubines()

    # 3. Children — bounded by the childbearing parent's fertile years (a
    #    mother past ~45 bears no newborns).
    own_births = []
    if anchor.age >= _ROMANCE_MIN and num_children > 0:
        if anchor.gender == "Female":
            bearer_age = anchor.age
        elif has_spouse and spouse_gender == "Female":
            bearer_age = spouse_age
        else:
            bearer_age = None

        _conc_ids = {k.id for k in concubines}

        def _add_child(i, dob, coparent_id):
            gender = random.choice(["Male", "Female"])
            child = generate_character(f"{prefix} Child {i+1}", _age_on_start(dob), gender, None, is_noble=anchor.is_noble, current_date=START_DATE)
            child.dob = dob
            _join_birth(child, dob, own_births)
            child.gen_coparent_id = coparent_id
            if coparent_id is not None and coparent_id in _conc_ids:
                # A concubine's child carries the mark live births carry
                # (lifecycle_engine); insert_into_db persists it and each
                # faith's succession law decides whether it matters.
                child.gen_birth_status = "concubine_born"
            child.religion_id = anchor.religion_id
            realm.add(child, relation="Child", relative_to=anchor)

        # 3a. CHOSEN child ages first (kin ages, custom only) — the sibling
        #     law: grouped by age, oldest first, one birth per group (twins,
        #     triplets), and one co-parent for the whole birth, picked for
        #     the group's first child. validate() has held each age to the
        #     parents' fertile years, so the bearer window below is not
        #     applied to them. A birth whose children NAME a parent (the
        #     wizard book; R9 made them all name the same one) hangs off
        #     that parent instead of the round-robin pick.
        _child_groups = {}
        for i, c in enumerate(chosen_child_ages):
            if c is not None:
                _child_groups.setdefault(c, []).append(i)
        for c in sorted(_child_groups, reverse=True):
            dob = _spaced_dob(c, c, [b for b, _ in own_births], required=True)
            _cp = _named_soul(chosen_child_parents[_child_groups[c][0]])
            if _cp is None:
                _cp = _pick_coparent(c, _child_groups[c][0])
            for i in _child_groups[c]:
                _add_child(i, dob, _cp.id if _cp is not None else None)

        for i in range(num_children):
            if chosen_child_ages[i] is not None:
                continue  # placed above, at the age the wizard chose
            if chosen_child_parents[i] == kin_ages.LOVER:
                continue  # the lover's child: db/lover_child.py adds it later
            _named = _named_soul(chosen_child_parents[i])
            if _named is not None:
                # A fate-age child by a NAMED parent: its age is rolled inside
                # the window of both parents (validate() and `_fit_named` made
                # it non-empty), and a twin roll may only join a birth of the
                # same parent — one womb.
                lo, hi = kin_ages.child_window(anchor.age, anchor.gender, _named.age)
                if hi < lo:
                    print(f"      * {prefix} Child {i+1} by {_named.name}: no age fits")
                    continue
                twin_of = None
                if own_births and random.random() < TWIN_CHANCE:
                    _open = [(d, s) for d, s in _open_births(own_births)
                             if getattr(s, "gen_coparent_id", None) == _named.id
                             and lo <= _age_on_start(d) <= hi]
                    if _open:
                        dob, twin_of = random.choice(_open)
                if twin_of is None:
                    dob = _spaced_dob(lo, hi, [b for b, _ in own_births], required=True)
                    if dob is None:
                        continue
                _add_child(i, dob, _named.id)
                continue
            max_child_age = anchor.age - _ROMANCE_MIN
            min_child_age = 0
            if bearer_age is not None:
                max_child_age = min(max_child_age, bearer_age - _ROMANCE_MIN)
                min_child_age = max(0, bearer_age - 45)
            if max_child_age < min_child_age:
                continue  # this pairing can't have borne another child
            twin_of = None
            if own_births and random.random() < TWIN_CHANCE:
                # Never a birth that already holds three (no quadruplets).
                _open = _open_births(own_births)
                if _open:
                    dob, twin_of = random.choice(_open)
            if twin_of is None:
                dob = _spaced_dob(min_child_age, max_child_age,
                                  [b for b, _ in own_births], required=is_custom)
                if dob is None:
                    continue
            if twin_of is not None:
                # Twins share one birth, so they share one mother: the twin
                # takes the co-parent of the sibling whose birthday it is,
                # never a fresh round-robin pick.
                _cp_id = getattr(twin_of, "gen_coparent_id", None)
            else:
                _cp = _pick_coparent(_age_on_start(dob), i)
                _cp_id = _cp.id if _cp is not None else None
            _add_child(i, dob, _cp_id)

    # 3b. The buried spouse. The marriage HAPPENED — the MARRIED_TO edge and
    #     the lineage stand, so the children still name their mother — but she
    #     died before the story begins, and every living pass already skips a
    #     gen_dead soul. The death falls AFTER the youngest of her children,
    #     the same rule the dead parents keep above.
    if widow_spouse and has_spouse:
        _hi = START_DATE - datetime.timedelta(days=365)
        _lo = START_DATE - datetime.timedelta(days=3650)
        if own_births:
            _floor = max(b for b, _ in own_births) + datetime.timedelta(days=30)
            if _floor > _lo:
                _lo = _floor
        if _lo > _hi:
            # A babe in the house: she cannot have died a year back, so the
            # grave is fresh — after the birth, still before the start.
            _hi = min(_lo, START_DATE - datetime.timedelta(days=1))
            _lo = min(_lo, _hi)
        spouse.gen_dead = True
        spouse.gen_died_on = _lo + datetime.timedelta(
            days=random.randint(0, (_hi - _lo).days))
        spouse.gen_death_cause = random.choice(GEN_DEATH_CAUSES)

    # 4. Concubines — here, after the children, in every family whose children
    #    name no concubine (above: `_conc_first`).
    if not _conc_first:
        _mint_concubines()

def _h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def generate_court(realm, liege):
    tier = liege.title_tier
    liege_religion = realm.get_religion(liege.religion_id)
    chaplain_title = liege_religion["chaplain_title"]
    
    council_roles = ["Chancellor", "Marshal", "Steward", "Spymaster", chaplain_title]

    # Celibate clergy keep no household. The boolean is the catalog's own —
    # `realm.get_religion` hands back the five-column legacy row, which has no
    # clergy block at all, so the catalog is asked directly.
    try:
        _clergy_marries = bool(
            religion_catalog.get(liege.religion_id)["clergy"].get("can_marry", True))
    except Exception:
        _clergy_marries = True

    _female_share = religion_catalog.female_officer_share(liege.religion_id)
    # Souls who already keep a household (spouse or children): a celibate
    # chaplain may be none of them.
    _has_family = set()
    for _e in realm.characters:
        _rel, _rto = _e["relation"], _e["relative_to"]
        if _rel == "Spouse":
            _has_family.add(_e["char"].id)
            if _rto is not None:
                _has_family.add(_rto.id)
        elif _rel == "Child" and _rto is not None:
            _has_family.add(_rto.id)
        elif _rel in ("Father", "Mother"):
            _has_family.add(_e["char"].id)

    def _courtier_household(npc, is_chaplain=False):
        """Every hired courtier arrives with a life, not alone at the gate.

        The forge used to mint each council seat and retinue role as a single
        soul, so a castle full of officers was a castle full of bachelors.
        The "orphan" preset means no parents and no siblings — a man who came
        to service from elsewhere — with the spouse on the historical roll and
        a child or two under `child_cap`, which holds the soul count (and the
        portrait bill) down. Kin-hired seats are NOT passed here: they already
        stand inside the ruler's own family.
        """
        if is_chaplain and not _clergy_marries:
            return
        generate_family(realm, npc, preset="orphan",
                        prefix=f"{npc.name}'s",
                        child_cap=(0 if npc.age < 22 else (1 if npc.age < 30 else 2)))
    # Only eligible family members of the LIEGE
    eligible_family = [entry["char"] for entry in realm.characters
                       if entry["relative_to"] == liege and entry["char"].age >= 16
                       and not getattr(entry["char"], "gen_dead", False)]  # no office for the departed
    
    for role in council_roles:
        hired = False
        
        # Determine valid candidates for this specific role
        valid_candidates = []
        for c in eligible_family:
            if any(r in council_roles for r in c.roles):
                continue  # one soul, one seat — a kinsman already on the
                          # council can't be handed a second office (the twin
                          # who was made BOTH marshal and spymaster)
            if role == chaplain_title:
                rest = liege_religion["clergy_gender_restriction"]
                if rest != "None" and c.gender != rest:
                    continue # Invalid gender for clergy
                if c.religion_id != liege.religion_id:
                    continue # Must be of the same religion
                if not _clergy_marries and c.id in _has_family:
                    continue # celibate clergy: no spouse, no children
            elif c.gender == "Female":
                # A kinswoman earns a secular seat only at the faith's odds —
                # hash-deterministic on (liege, role, kinswoman): no rng draw.
                if _h01(f"nepotism_sex|{liege.id}|{role}|{c.id}") >= _female_share:
                    continue
            valid_candidates.append(c)

        # 20% Nepotism Chance
        if valid_candidates and random.random() < 0.20:
            nepotism_hire = random.choice(valid_candidates)
            if role not in nepotism_hire.roles:
                nepotism_hire.roles.append(role)
                nepotism_hire.council_of = liege.id  # whose council seat this is
                hired = True

        if not hired:
            age = random.randint(25, 65)
            # If generating a chaplain, force gender if restricted
            if role == chaplain_title:
                gender = random.choice(["Male", "Female"])
            else:
                gender = "Female" if random.random() < _female_share else "Male"
            if role == chaplain_title and liege_religion["clergy_gender_restriction"] != "None":
                gender = liege_religion["clergy_gender_restriction"]

            npc = generate_character(f"Court {role}", age, gender, None, is_noble=False, current_date=START_DATE)
            npc.religion_id = liege.religion_id
            npc.council_of = liege.id  # the council IS the ruler's own (CK3 rule)
            realm.add(npc, role=role, relative_to=liege)
            # His wife and children hang off HIM (relative_to=npc) and carry
            # no council_of of their own — the office is his alone, and the
            # enrichment tier keeps them thin until the lord meets them.
            _courtier_household(npc, is_chaplain=(role == chaplain_title))
            
    weights = {}
    if tier == "Count":
        weights = {"Captain of the Guard": 1.0, "Master of Hounds": 0.4, "Physician": 0.3, "Jester": 0.1}
    elif tier == "Duke":
        weights = {"Captain of the Guard": 1.0, "Physician": 0.7, "Master of Hounds": 0.6, "Food Taster": 0.3, "Jester": 0.3, "Antiquarian": 0.1, "Executioner": 0.1}
    elif tier == "King":
        weights = {"Captain of the Guard": 1.0, "Physician": 1.0, "Food Taster": 1.0, "Jester": 0.9, "Executioner": 0.7, "Antiquarian": 0.5, "Astrologer": 0.4}
    elif tier == "Emperor":
        weights = {"Captain of the Guard": 1.0, "Physician": 1.0, "Food Taster": 1.0, "Jester": 0.9, "Executioner": 0.7, "Antiquarian": 0.5, "Astrologer": 0.4, "Court Musician": 1.0, "Master of Swans": 0.6, "Cupbearer": 1.0}
        
    for role, probability in weights.items():
        if random.random() <= probability:
            age = random.randint(18, 60)
            if role in ("Captain of the Guard", "Executioner"):
                gender = "Female" if random.random() < _female_share else "Male"
            else:
                gender = random.choice(["Male", "Female"])
            npc = generate_character(f"{tier}'s {role}", age, gender, None, is_noble=False, current_date=START_DATE)
            npc.religion_id = liege.religion_id
            npc.council_of = liege.id  # court retinue belongs to this ruler too
            realm.add(npc, role=role, relative_to=liege)
            _courtier_household(npc)

def calculate_line_of_succession(realm, holder_id, law="Agnatic-Cognatic Primogeniture"):
    """
    Calculates the sorted list of heirs for a title holder based on the specified law.
    Returns a list of character IDs in order of succession.
    """
    heirs = []
    
    # 1. Find all children of this holder
    children = []
    for entry in realm.characters:
        char = entry["char"]
        if entry["relation"] == "Child" and entry["relative_to"] and entry["relative_to"].id == holder_id:
            children.append(char)
        elif entry["relation"] in ["Father", "Mother"] and entry["relative_to"] and char.id == holder_id:
            # The relative_to is the child!
            children.append(entry["relative_to"])
            
    # Remove duplicates
    children = {c.id: c for c in children}.values()

    # ONE ordering implementation for worldgen and the live engine —
    # death_engine.order_heirs (legitimacy filter, enatic/agnatic branches;
    # religion epic M9 killed the two-copy sync hazard here).
    from db.death_engine import order_heirs

    def _as_dicts(chars):
        # A forged concubine's child ('concubine_born') or the lover's child
        # ('bastard', db/lover_child.py) carries its status from the forge
        # (the wizard book, E4); every other soul is trueborn.
        return [{"cid": c.id, "dob": c.dob, "gender": c.gender,
                 "birth_status": getattr(c, "gen_birth_status", "legitimate")
                 or "legitimate"} for c in chars]

    heirs.extend(k["cid"] for k in order_heirs(_as_dicts(children), law))

    # If no children, check siblings of the holder
    if not heirs:
        parents = []
        for entry in realm.characters:
            char = entry["char"]
            if entry["relation"] in ["Father", "Mother"] and entry["relative_to"] and entry["relative_to"].id == holder_id:
                parents.append(char.id)

        siblings = []
        for entry in realm.characters:
            char = entry["char"]
            if entry["relation"] == "Child" and entry["relative_to"] and entry["relative_to"].id in parents:
                if char.id != holder_id:
                    siblings.append(char)
            elif entry["relation"] in ["Father", "Mother"] and entry["relative_to"] and char.id in parents:
                if entry["relative_to"].id != holder_id:
                    siblings.append(entry["relative_to"])

        siblings = {s.id: s for s in siblings}.values()
        heirs.extend(k["cid"] for k in order_heirs(_as_dicts(siblings), law))

    return heirs

def _realm_religion(pp):
    """The liege's faith — his court and the state religion follow it.
    A fate-rolled realm draws only from the wizard-offered live faiths —
    never the secret-only or legacy anchors that are seeded for edge
    integrity."""
    if pp.realm_religion_id == "random":
        return random.choice([r["id"] for r in religion_catalog.wizard_religions()])
    return pp.realm_religion_id


# Set once before enrichment (single-gen process; workers only read it): the
# player, so an intro NPC's own enrichment call writes BOTH sides of a shared
# memory — its edge-memory of the lord, and the lord's memory of it.
_LORD_ID = None
_LORD_NAME = None
# The lord's own station and age, for the same reason every other associate now
# carries them: when the lord is not already in this soul's relationship map the
# entry is built from these globals alone, and a bare name is what produced the
# glance-across-the-hall memory in the first place.
_LORD_STATION = None
_LORD_AGE = None
_LORD_GENDER = None
_LORD_DOB = None


def _looks_age_field(char):
    """{"looks_age": N} for a vampire whose body shows fewer years than it has
    lived (turned_age in the physique JSON, vampire.apparent_age), else {} —
    rule 7c tells the model what the field means."""
    try:
        from db import vampire as _vamp
        age = getattr(char, "age", None)
        shown = _vamp.apparent_age(getattr(char, "physique", None), age)
        if age is not None and shown is not None and int(shown) < int(age):
            return {"looks_age": int(shown)}
    except Exception:
        pass
    return {}


def _physique_line(char):
    """The rolled body as ONE compact line for prompt injection — the LLM's
    eyes on this soul (see db/physique.py)."""
    from db.physique import describe_physique, get_physique
    # cid + traits: the cid lets a sheet rolled before the face fields existed
    # derive one anyway, and the traits stop a Homely soul being handed rolled
    # face marks on top of the dealt flaws that `face_flaws` already carries.
    return describe_physique(
        get_physique(getattr(char, "physique", "")), char.gender, char.age,
        cid=getattr(char, "id", None),
        physical_traits=getattr(char, "physical_traits", None),
        hidden_traits=getattr(char, "hidden_traits", None),
        bust_and_seat=False)


# Re-exported from db.bond_rules, which holds them dependency-free so the
# dossier route can read LOVER_MIN_AGE without importing this module (and, with
# it, the whole scipy stack) on a hot request path. See db/bond_rules.py.
from db.bond_rules import LOVER_MIN_AGE, LOVER_MIN_OPINION  # noqa: F401
from db.bond_rules import (NPC_LOVER_STRONG, NPC_LOVER_WEAK,  # noqa: F401
                           npc_lover_pair_ok)


def lover_half_eligible(a, b, attraction, opinion):
    """One direction of a lover bond: of age on BOTH sides, drawn to them,
    and not past forgiving. Attraction alone once made loveless — and
    under-age — pairings (a 15-year-old sister who despised the lord still
    became his lover on a high attraction roll)."""
    return (getattr(a, "age", 0) >= LOVER_MIN_AGE
            and getattr(b, "age", 0) >= LOVER_MIN_AGE
            and attraction >= 80
            and opinion >= LOVER_MIN_OPINION)


def is_sexuality_compatible(char_a, char_b):
    """Would A seek B at all? One direction only — call it both ways.

    Was a closure inside insert_into_db, reachable only by the player's
    suitor list. The secret-partner pass needs the same rule, and a pairing
    law that lives in one function's scope is a law half the engine cannot
    obey. "Asexual / Undeveloped" (the under-13 value) is caught by the same
    prefix as "Asexual"; those souls are outside every age gate anyway.
    """
    sx = (getattr(char_a, "sexuality", "") or "")
    if sx.startswith("Asexual"):
        return False
    if sx == "Heterosexual" and char_a.gender == char_b.gender:
        return False
    if sx == "Homosexual" and char_a.gender != char_b.gender:
        return False
    return True


# --- A SECRET WITH TWO PEOPLE IN IT ------------------------------------------
#
# The server picks the second party. It does NOT read the prose back to find
# out who the model chose, which is what the old `_MUTUAL_ACT_RX` scan did --
# and that scan was DEAD: measured on earth-9, all 37 secrets in the realm
# matched it ZERO times, because the generator's voice had drifted to the
# third person while the regex still looked for "lay with" and "together we".
# Every mutual secret in every world forged since that drift was one-sided.
#
# So the deed is decided by the dice, the partner by this pass, and the model
# is told who it was. Measured 12/12 obedience across the three traits when
# the profile carries a fixed partner among decoys -- and in the same spike,
# left to choose freely, the model picked a ONE-YEAR-OLD sister. Partner
# choice is not the model's to make.
_TWO_WAY_TRAITS = ("Incestuous", "Adulterer", "Against Nature")
# THE ORDER A HOLDER'S TWO-WAY TRAITS ARE DEALT IN (2026-11-22), whatever
# order the dice or the wizard's clicks left them in hidden_traits: a kin pair
# can satisfy Against Nature (same sex) and Adulterer (the adultery law) too,
# so Incestuous goes first; a same-sex pair can satisfy Adulterer, so Against
# Nature before it. In the raw order a lord who clicked Adulterer first was
# dealt a non-kin affair and then lost the Incestuous he chose.
_TWO_WAY_ORDER = ("Incestuous", "Against Nature", "Adulterer")


def _two_way_in_order(traits):
    have = set(traits or ())
    return [t for t in _TWO_WAY_ORDER if t in have]


def _sp_age(c):
    return getattr(c, "age", 0) or 0


def _mutual_sexuality(a, b):
    return is_sexuality_compatible(a, b) and is_sexuality_compatible(b, a)


# THE ADULTERY LAW OVER THE LIVE PASSES (user, drama arcs rounds 3 and 5).
# A live lover pair where either party is married to a third soul is
# adultery, and adultery is the Adulterer trait's: it stands only where BOTH
# hold it. Married-ness is read from past_dealer.marriage_spans on
# START_DATE — never spouse_pairs alone, which holds dead spouses and misses
# the anchors' parents (Argon diff review, finding 3). Where the dice or the
# player made the pair (assign_secret_partners, the lover the wizard asked
# for) BOTH are given the trait; where the forge would merely find one
# (assign_player_bonds, the organic and NPC lover passes) the pair is not
# formed. Spouses are never each other's lover edge.
_ADULTERER = "Adulterer"
_AGAINST_NATURE = "Against Nature"


def forge_marriage_spans(realm, spouse_pairs=None):
    """{cid: [(wed, end_or_None, spouse_id)]} for the realm as it stands —
    past_dealer.marriage_spans on START_DATE over the graph-to-be's parent
    links. A (a, b) of `spouse_pairs` the spans do not hold (a wedding day
    that could not be reckoned; a synthetic house with no relation entries)
    is added as a marriage of unknown day — standing from the first day,
    ended at either one's gen_died_on — so no marriage the caller knows of
    is lost. {} when nothing can be reckoned (the caller then sees nobody
    married, and says so)."""
    from db import past_dealer as _pd
    try:
        spans = _pd.marriage_spans(realm, START_DATE, _gen_parent_links(realm))
    except Exception as exc:
        print(f"[adultery-law] marriage years not reckoned: {exc}")
        spans = {}
    if spouse_pairs:
        by_id = {e["char"].id: e["char"] for e in realm.characters}
        for a, b in spouse_pairs:
            if a == b or any(sp == b for _w, _e, sp in spans.get(a, ())):
                continue
            end = None
            for c in (by_id.get(a), by_id.get(b)):
                if c is not None and getattr(c, "gen_dead", False):
                    d = _pd._as_date(getattr(c, "gen_died_on", None)) or datetime.date.min
                    end = d if end is None else min(end, d)
            spans.setdefault(a, []).append((datetime.date.min, end, b))
    return spans


def _wed_to_another(spans, cid, other_id, since=None):
    """Was `cid` married to a soul other than `other_id` on START_DATE (or on
    any day from `since` to START_DATE when `since` is given)?"""
    from db import past_dealer as _pd
    if since is None:
        return bool(_pd.wed_on(spans, cid, START_DATE, exclude=other_id))
    return bool(_pd._wed_during(spans, cid, since, START_DATE, exclude=other_id))


def _ever_spouses(spans, a_id, b_id):
    return any(sp == b_id for _w, _e, sp in (spans or {}).get(a_id, ()))


def live_pair_lawful(spans, a, b):
    """May a live lover pair a-b be FORMED as it stands? Never spouses; and
    when either is married to a third soul on START_DATE, only if both
    already hold Adulterer."""
    if _ever_spouses(spans, a.id, b.id):
        return False
    if _wed_to_another(spans, a.id, b.id) or _wed_to_another(spans, b.id, a.id):
        return (_ADULTERER in (getattr(a, "hidden_traits", None) or [])
                and _ADULTERER in (getattr(b, "hidden_traits", None) or []))
    return True


def _law_adulterer(realm, soul, partner, why, mark_held=True):
    """`soul`'s live pair with `partner` is adultery: give it Adulterer if it
    lacks it, and record — whether or not it held the trait already — that
    its Adulterer is satisfied by that pair (realm.law_adulterers = {cid:
    partner id}: the partner pass deals no second affair for it and never
    drops it; the past dealer neither deals nor drops it). Appends; never
    replaces. True when the trait was added. `mark_held=False` records only a
    trait the law ADDED: a soul that already held Adulterer keeps its own
    path (the lord's chosen Adulterer still gets its own secret partner)."""
    _h = list(getattr(soul, "hidden_traits", None) or [])
    if _ADULTERER in _h and not mark_held:
        return False
    law = dict(getattr(realm, "law_adulterers", None) or {})
    law.setdefault(soul.id, partner.id)
    realm.law_adulterers = law
    if _ADULTERER in _h:
        return False
    soul.hidden_traits = _h + [_ADULTERER]
    _added = list(getattr(realm, "law_added_adulterer", None) or [])
    _added.append(soul.id)
    realm.law_added_adulterer = _added
    print(f"      * [adultery-law] {soul.name} holds Adulterer: {why}")
    return True


def _inclined_to_same_sex(c):
    return (getattr(c, "sexuality", "") or "") in ("Homosexual", "Bisexual")


def _partner_candidates(trait, holder, pool, parent_map, spouse_pairs,
                        spans=None, one_way=False, lord=False):
    """Everyone this soul could plausibly have done it WITH.

    `one_way` (MAKE ONE FIT, 2026-11-22): for Incestuous and Adulterer, a soul
    the HOLDER is drawn to need not be drawn back (never an Asexual one);
    assign_secret_partners asks for these only when no mutual candidate is
    left, and makes the one it picks Bisexual at the commit.
    `lord` (the holder is the player): an UNWED or widowed lord's Adulterer
    is with a soul married to a third soul on START_DATE (user D3) - the
    marriage his affair betrays is theirs. Needs `spans`.

    `spans` (forge_marriage_spans) — when given, "married" is read from the
    marriage years on START_DATE, and nobody the holder was EVER wed to is a
    candidate for any trait (spouses are never each other's lover edge).

    AGAINST NATURE (user, round 6): a same-sex adult, not close kin, never
    asexual — and NOT required to be inclined already: "if just one person has
    it, it MAKES another person have enough attraction". The holder must be
    inclined to his own sex; assign_secret_partners prefers a partner who is,
    and makes a Heterosexual pick Bisexual."""
    out = []
    holder_spouses = {b for (a, b) in spouse_pairs if a == holder.id}
    if spans is not None:
        holder_spouses |= {sp for _w, _e, sp in spans.get(holder.id, ())}
        has_spouse = _wed_to_another(spans, holder.id, None)
    else:
        has_spouse = bool(holder_spouses)
    for other in pool:
        if other.id == holder.id or getattr(other, "gen_dead", False):
            continue
        if _sp_age(other) < LOVER_MIN_AGE or _sp_age(holder) < LOVER_MIN_AGE:
            continue
        if spans is not None and other.id in holder_spouses:
            continue
        if trait == _AGAINST_NATURE:
            if other.gender != holder.gender:
                continue
            if not is_sexuality_compatible(holder, other):
                continue
            if (getattr(other, "sexuality", "") or "").startswith("Asexual"):
                continue
            if closely_related(parent_map, holder.id, other.id):
                continue
            out.append(other)
            continue
        if one_way:
            if (not is_sexuality_compatible(holder, other)
                    or (getattr(other, "sexuality", "") or "").startswith("Asexual")):
                continue
        elif not _mutual_sexuality(holder, other):
            continue
        kin = closely_related(parent_map, holder.id, other.id)
        if trait == "Incestuous":
            if not kin:
                continue
        elif trait == "Adulterer":
            # An adulterer needs a marriage to betray, and the third party is
            # not their own spouse. Kin are excluded: an affair with kin is
            # what the Incestuous trait is for, and dealing it here would put
            # two different scandals on one deed.
            if other.id in holder_spouses or kin:
                continue
            if not has_spouse and not (
                    lord and spans is not None
                    and _wed_to_another(spans, other.id, holder.id)):
                continue
        else:
            continue
        out.append(other)
    return out


# The lord's tastes in his OWN secret partner's fit: points per preference she
# meets. Eleven clears the ten-point draw window below, so one met preference
# lifts a near-age candidate out of a draw with those who meet none.
_SP_TASTE_BONUS = 11


def _clear_pair_bond_flags(relationships_map, a_id, b_id, kinds):
    """Take `kinds` ('rival', 'friend') off the enrichment payload's rows
    between two souls, both directions — the undoing of
    _set_player_bond_flag and of the +/-80 sweep, for a pair the graph will
    not bond that way."""
    keys = {"rival": "is_rival", "friend": "is_friend"}
    for owner, target in ((a_id, b_id), (b_id, a_id)):
        for row in (relationships_map or {}).get(owner, []) or []:
            if row["char"].id != target:
                continue
            for k in kinds:
                if keys.get(k) in row:
                    row[keys[k]] = False


def _strike_player_bond(realm, soul, player_id, relationships_map):
    """THE SECRET WINS (hartsvale 2026-09-29). The lord CHOSE his hidden
    trait in the wizard, and the only soul it can be with is one of his
    forge-chosen friends or rivals: take her, and strike that bond from the
    record — a soul is in exactly one of the lord's bonds, and a rival who
    is also his lover is two stories the dossier cannot both tell. Returns
    the struck kind (None when she held no bond)."""
    rec = list(getattr(realm, "player_bonds", None) or [])
    kinds = [k for c, k, _n in rec if c == soul.id and k in ("friend", "rival")]
    if not kinds:
        return None
    realm.player_bonds = [b for b in rec if not (b[0] == soul.id and b[1] in kinds)]
    _clear_pair_bond_flags(relationships_map, soul.id, player_id, kinds)
    # A pick fetched from the other court keeps her place in the intro cast
    # and her name both ways — as what she now is to him.
    extra = getattr(realm, "gen_met_extra", None)
    if extra:
        realm.gen_met_extra = [((c, "lover", n) if c == soul.id and k in kinds else (c, k, n))
                               for c, k, n in extra]
    print(f"      * {soul.name} was the lord's {kinds[0]} — the secret he chose "
          f"can be with no one else; the {kinds[0]} bond is struck")
    return kinds[0]


def _adultery_floor_year(spans, a, b):
    """The first year whose Jan 1 a marriage of `a` or `b` to a third soul,
    standing on START_DATE, already stood (the earliest over the pair), or
    None when neither is so wed. Never after START_DATE.year."""
    best = None
    for x, y in ((a, b), (b, a)):
        for w, e, sp in (spans or {}).get(x.id, ()):
            if sp == y.id or w > START_DATE or (e is not None and e < START_DATE):
                continue
            yr = w.year if (w.month, w.day) == (1, 1) else w.year + 1
            yr = min(yr, START_DATE.year)
            best = yr if best is None else min(best, yr)
    return best


# AN AFFAIR KEEPS TO ITS OWN STATION, MOSTLY (user, 2026-11-22: "adulterer
# would be more likely to be someone in their own social class"). Three ranks
# from the one station resolver (outfit_store.station_of): the nobility; the
# middling sort (officers, fighting men, clergy, merchants); the common folk
# (servants, commoners). Each rank between an Adulterer pair costs this many
# points in the partner fit - a preference, not a gate: an attraction strong
# enough still crosses it.
_SP_CLASS_STEP = 25
_CLASS_RANK = {"noble": 3, "officer": 2, "martial": 2, "clergy": 2,
               "merchant": 2, "servant": 1, "commoner": 1}


def _class_rank(c):
    try:
        from db import outfit_store
        st = outfit_store.station_of(getattr(c, "is_noble", False),
                                     getattr(c, "roles", None),
                                     getattr(c, "title_tier", None))
    except Exception:
        st = "noble" if getattr(c, "is_noble", False) else "commoner"
    return _CLASS_RANK.get(st, 1)


def assign_secret_partners(realm, parent_map, spouse_pairs, player_id=None,
                           relationships_map=None, only=None, predealt=None,
                           defer_npc_adulterer=False):
    """Give every two-way scandal a real second soul, or take it away.

    `defer_npc_adulterer` (drama arcs Stage S; run_pipeline only): an NPC
    Adulterer with no live second soul KEEPS the trait and is recorded on
    `realm.adulterer_pending` instead of in `dropped`, so db/past_dealer can
    deal him a PAST adultery (an ended affair or one night, while he or the
    other was wed); past_dealer drops the trait, as this pass did, when no
    past fits either. The player's draw and every other trait are untouched.
    The same flag defers an NPC AGAINST NATURE holder with no same-sex
    candidate (`realm.against_nature_pending`, round 6): past_dealer deals
    him a past same-sex affair or night, and drops the trait only when that
    finds nobody either.

    THE ADULTERY LAW (rounds 3 and 5): every pair this pass deals, of any of
    the three traits, where either soul was married to a third soul on any
    day from the pair's `since` to START_DATE (forge_marriage_spans), gives
    BOTH souls Adulterer (`_law_adulterer`, recorded in
    realm.law_adulterers). A soul so recorded keeps its Adulterer when its
    own turn comes and is dealt no second affair: the pair IS its adultery
    (as is the lord's lover bond the law marked in force_player_lover).

    `only=(holder_id, trait)` — deal_lord_incest_first's PRE-DEAL: this one
    holder, and only when `trait` is his FIRST two-way trait (the one the full
    pass would deal him); nothing else is touched. A pre-deal that finds no
    second soul drops nothing and leaves the trait for the full pass to settle
    by its own path. `realm.secret_pairs` is not written.
    `predealt` — the full pass's knowledge of that pre-deal: a holder already
    standing in one of these (holder_id, other_id, trait) triples is emitted
    in his own place in the holder order (pairs, `taken`, the payload's flags)
    exactly as if dealt there.

    Runs BEFORE enrichment, because enrichment is what writes the secret and
    it must be told the partner's name. Returns (pairs, dropped) where pairs
    is a list of (a_id, b_id, trait) for the edge-writing pass in
    insert_into_db to turn into IS_LOVER and an attraction floor.

    THE LORD'S CIRCLE (hartsvale 2026-09-29: his rival Gerd was drawn as his
    Incestuous lover, and the dossier called her both). When the holder is
    the player and the draw lands on one of his forge-chosen FRIENDS or
    RIVALS (`realm.player_bonds`), the draw is made again among the
    candidates outside his circle; only when there are none does the secret
    win and the bond get struck (_strike_player_bond). A draw that never
    lands in his circle is exactly today's. `relationships_map`, when given,
    is the enrichment payload: no pair keeps an is_rival flag (the graph
    writes no IS_RIVAL between a secret pair), and the lord's partner no
    is_friend either.
    """
    pool = [e["char"] for e in realm.characters
            if not getattr(e["char"], "gen_dead", False)]
    by_id = {c.id: c for c in pool}
    pairs, dropped = [], []
    taken = set()          # a soul is somebody's secret only once
    _circle = ({c for c, k, _n in (getattr(realm, "player_bonds", None) or [])
                if k in ("friend", "rival")} if player_id else set())
    _predealt = set(predealt or ())
    spans = forge_marriage_spans(realm, spouse_pairs)
    for holder in pool:
        if only and holder.id != only[0]:
            continue
        traits = list(getattr(holder, "hidden_traits", None) or [])
        for trait in _two_way_in_order(traits):
            if trait not in _TWO_WAY_TRAITS:
                continue
            if only and trait != only[1]:
                break      # the pre-deal is his FIRST two-way trait or nothing
            # ALREADY SOMEBODY'S SECOND SOUL. Being taken as a partner is
            # itself a pairing, so a holder who has one must not go looking
            # for another -- doing so overwrote the pointer he was already
            # standing at the far end of, and left the first pair naming a
            # man whose own prose named somebody else. If the deed he was
            # taken for is the deed he holds, he is done; if not, this second
            # scandal has no room left and goes.
            already = getattr(holder, "secret_partner", None)
            if already and only:
                return pairs, dropped   # a pre-deal never touches a dealt soul
            if trait == _ADULTERER and holder.id in (
                    getattr(realm, "law_adulterers", None) or {}):
                # HIS ADULTERY IS ALREADY DEALT (the adultery law): the live
                # pair he stands in, or the lord's lover bond the law gave him
                # the trait for. Neither a second affair nor a drop.
                continue
            if already and (holder.id, already.get("id"), trait) in _predealt:
                # DEALT BEFORE THE LOVER'S CHILD (deal_lord_incest_first):
                # the pair is recorded here, in his own place, as if drawn now.
                taken.add(already.get("id"))
                taken.add(holder.id)
                pairs.append((holder.id, already.get("id"), trait))
                print(f"      * {trait}: {holder.name} <-> {already.get('name')}")
                if relationships_map is not None:
                    _clear_pair_bond_flags(
                        relationships_map, holder.id, already.get("id"),
                        ("rival", "friend") if (player_id and holder.id == player_id)
                        else ("rival",))
                continue
            if already:
                if (trait == _AGAINST_NATURE and already.get("trait") == "Incestuous"
                        and already.get("gender") == holder.gender):
                    # A SAME-SEX KIN PAIR IS AGAINST NATURE TOO (2026-11-22):
                    # the deed law (deeds.intimacy_traits) makes both of them
                    # Against Nature the moment it is lived, so it is kept, and
                    # the partner holds it as well — never one-sided.
                    _po = by_id.get(already.get("id"))
                    if _po is not None:
                        _ph = list(getattr(_po, "hidden_traits", None) or [])
                        if trait not in _ph:
                            _po.hidden_traits = _ph + [trait]
                    continue
                if already.get("trait") != trait:
                    holder.hidden_traits = [t for t in holder.hidden_traits
                                            if t != trait]
                    dropped.append((holder.name, trait))
                continue
            _is_lord = bool(player_id and holder.id == player_id)
            # CHOSEN, not rolled (Carbon 11-22): the overrides below are for a
            # secret the player picked. A realm built outside run_pipeline (the
            # probes) carries no record, and counts the lord's secrets chosen.
            _pcs = getattr(realm, "player_chosen_secrets", None)
            _chosen = _is_lord and (_pcs is None or trait in _pcs)
            cands = _partner_candidates(trait, holder, pool, parent_map,
                                        spouse_pairs, spans=spans, lord=_is_lord)
            # NO FALLBACK ONTO A TAKEN SOUL. An `or` here let one man be two
            # people's secret: the second assignment overwrote his own
            # `secret_partner`, so his prose named one lover while his first
            # lover's prose still named him -- a three-cornered contradiction
            # in the graph. A soul is in exactly one of these, or the trait
            # goes. (Caught by the synthetic-house test, not by review.)
            # ...except, for the lord's own draw, the lover he asked for in the
            # wizard: force_player_lover anchors her secret to HIM (round 7),
            # and she stays in his field exactly as she stood before that
            # anchor existed, so his draw is unchanged.
            def _untaken(lst):
                return [c for c in lst
                        if c.id not in taken and c.id != player_id
                        and (not getattr(c, "secret_partner", None)
                             or (player_id and holder.id == player_id
                                 and c.secret_partner.get("id") == player_id))]
            cands = _untaken(cands)
            if _is_lord and trait == _ADULTERER:
                # HIS ADULTERY IS THE LOVER ALREADY ANCHORED TO HIM (Neon,
                # 11-22): force_player_lover (the lover's child, Start with
                # lovers) gave a married pair Adulterer and pointed her
                # secret_partner at him; a second draw here left her pointing at
                # him while his own pointed elsewhere - a one-sided secret.
                _anch = [c for c in cands
                         if (getattr(c, "secret_partner", None) or {}).get("id") == player_id
                         and (c.secret_partner.get("trait") == _ADULTERER)]
                if _anch:
                    cands = _anch[:1]
            # MAKE ONE FIT (user D2/D4, 2026-11-22): when nobody left in the
            # field is drawn back, the souls the HOLDER is drawn to join it —
            # for Incestuous (every holder) and the lord's own Adulterer — and
            # the one the draw below picks is made Bisexual at the commit, as
            # Against Nature's partner is. Only when NO mutual candidate is
            # left untaken: a world that dealt a pair before deals it now.
            # Nobody's sexuality changes before the pick.
            if not cands and (trait == "Incestuous"
                              or (trait == _ADULTERER and _chosen)):
                cands = _untaken(_partner_candidates(
                    trait, holder, pool, parent_map, spouse_pairs, spans=spans,
                    one_way=True, lord=_is_lord))
            # THE LORD'S TASTES ARE A GATE (user, 2026-09-30: "I don't think a
            # lover should be eligible if they don't match the criteria. I'd
            # rather one less lover if there really isn't anyone else
            # eligible."). For HIS scandal only, a soul who misses a taste he
            # SET (body type, hair, age range — each binds when set, user
            # 2026-09-30) is no candidate at all — and when that leaves
            # nobody, the trait goes by the very path just below, as for any
            # holder with no second soul. NOR IS A HOMELY OR HIDEOUS SOUL, with
            # his tastes set or blank (user, 2026-09-30: "excluding homely and
            # ugly (hideous) from the selection"): the one lover gate,
            # `_player_lover_matches`. Every NPC holder filters nothing.
            #
            # KIN FALLBACK (user, 2026-09-30): for the lord's OWN draw ONLY,
            # if the trait is Incestuous the kin pool is often tiny (a handful
            # of close relatives) and every one of them can fail the tastes gate
            # (e.g. age-range set 18-36, mother is 37, sisters wrong body type).
            # Tastes stay a preference, not a wall, for this draw: if at least
            # one candidate passes _player_lover_matches, choose among those
            # exactly as today (the gate is still strict when anyone clears it).
            # If NONE pass, do NOT drop the draw -- pick the BEST-FITTING kin
            # candidate by: (1) fewest taste misses, (2) least age outside the
            # window, (3) not Homely/Hideous before Homely/Hideous, (4) the
            # existing sort order for ties. NPC holders are unaffected.
            _tastes = (getattr(realm, "player_tastes", None) or {}) \
                if (player_id and holder.id == player_id) else {}
            # ...and since 2026-11-22 (user D1: a secret he CHOSE holds) the
            # same fallback serves all three of his two-way traits; ordinary
            # lovers keep the hard gate.
            _lord_kin_draw = _is_lord and (trait == "Incestuous" or _chosen)
            if player_id and holder.id == player_id:
                _passing = [c for c in cands if _player_lover_matches(realm, c)]
                if _passing:
                    cands = _passing
                elif _lord_kin_draw and cands:
                    # FALLBACK: tastes are a preference, not a wall, for kin.
                    # Rank by (taste_misses, age_overshoot, is_unlovely).
                    def _kin_taste_misses(c):
                        return _lord_taste_misses(_tastes, c)

                    cands = sorted(cands, key=lambda c: (_kin_taste_misses(c), c.id))
                    _best = cands[0]
                    _bm = _kin_taste_misses(_best)[0]
                    # Only the souls tied for the best fit go on: the scorer
                    # below re-sorts by its own terms and must not reach past
                    # a closer fit for a worse one.
                    _bk = _kin_taste_misses(_best)
                    cands = [c for c in cands if _kin_taste_misses(c) == _bk]
                    print(f"[secret] {holder.name}: no {trait} partner fits the "
                          f"lord's tastes - best fit {_best.name} ({_bm} taste(s) missed)")
                    # cands is now sorted; _fit below re-sorts by attraction,
                    # which is correct -- kin attraction still governs the final
                    # pick among these non-matching candidates.
                else:
                    cands = []   # no kin at all; drop by the path below
            if trait == _AGAINST_NATURE and cands:
                # THOSE ALREADY INCLINED FIRST (round 6): a Homosexual or
                # Bisexual soul when there is one; the fit sort below then
                # ranks them as it ranks everyone.
                _incl = [c for c in cands if _inclined_to_same_sex(c)]
                if _incl:
                    cands = _incl
            if not cands and only:
                return pairs, dropped   # the full pass drops it, by its own path
            if not cands and defer_npc_adulterer and trait == _AGAINST_NATURE                     and holder.id != player_id:
                # NO SAME-SEX SOUL TO HAND — PERHAPS A PAST ONE (round 6).
                _pend = list(getattr(realm, "against_nature_pending", None) or [])
                if holder.id not in _pend:
                    _pend.append(holder.id)
                realm.against_nature_pending = _pend
                continue
            if not cands and defer_npc_adulterer and trait == "Adulterer"                     and holder.id != player_id:
                # NO LIVE SECOND SOUL — BUT PERHAPS A PAST ONE (user, round 1:
                # "an Adulterer may have a history"). The trait waits for
                # db/past_dealer, which deals the past adultery or drops it
                # exactly as below. Only an NPC; the lord's draw is his own.
                _pend = list(getattr(realm, "adulterer_pending", None) or [])
                if holder.id not in _pend:
                    _pend.append(holder.id)
                realm.adulterer_pending = _pend
                continue
            if not cands:
                # NO SECOND SOUL, NO SECRET. Shipping it anyway is what put an
                # affair with a twin in the chronicle and nothing whatever in
                # the graph.
                holder.hidden_traits = [t for t in holder.hidden_traits
                                        if t != trait]
                dropped.append((holder.name, trait))
                continue
            # Deterministic per soul, and the warmest candidate wins so the
            # attraction edge we are about to floor is not a fresh invention.
            #
            # THE GAP IN YEARS COUNTS, FOR EVERY HOLDER (2026-09-22). The
            # player is skipped by the attraction loop, so his `attractions`
            # is empty and this sort was uuid order: a mother forty-four
            # years older stood level with a twin, and the seeded draw below
            # took her one time in three. NPCs carried the gap only inside
            # the attraction roll, where a +/-70 die outvotes it. So the
            # attraction's own age term (generator.calculate_attraction: two
            # points a year past fifteen) is added here on its own account,
            # and the draw is made among the top three ONLY where they stand
            # within ten points (five years) of the best — a parent is drawn
            # when no near-age kin exists, not beside one. (Thirty was tried
            # first: a mother of twenty-eight years' gap still took the draw
            # beside a twin a third of the time.)
            rng = random.Random(f"secretpartner:{holder.id}:{trait}")
            # THE LORD'S TASTES (appearance M5, review decision 1): for HIS
            # scandal only, a bonus per set taste she meets — and only
            # within fifteen years of him, so among those the gate above let
            # through, generation still outranks looks (a matching mother
            # never beats a matching near-age sibling: cc9a78b). _fit stays a
            # scalar for the ten-point window below; blank tastes add 0.

            _hold_rank = _class_rank(holder) if trait == _ADULTERER else None

            def _fit(c):
                gap = abs(_sp_age(holder) - _sp_age(c))
                bonus = 0
                if _tastes and gap <= 15:
                    bonus = _SP_TASTE_BONUS * _phys_taste.tastes_fit(_tastes, c)[1]
                # An Adulterer's partner is mostly of his own station (user 11-22).
                cls = (_SP_CLASS_STEP * abs(_hold_rank - _class_rank(c))
                       if _hold_rank is not None else 0)
                return (holder.attractions.get(c.id, 0)
                        - (max(0, gap - 15) * 2) + bonus - cls)
            cands.sort(key=lambda c: (-_fit(c), c.id))

            def _draw(lst, r):
                _short = [c for c in lst[:3] if _fit(c) >= _fit(lst[0]) - 10]
                return _short[0] if len(_short) == 1 else r.choice(_short)
            other = _draw(cands, rng)
            if player_id and holder.id == player_id and other.id in _circle:
                # NOT HIS FRIEND OR HIS RIVAL, while anyone else will do: the
                # same draw among the rest, on its own stream.
                # ...but only while the rest stand within the draw's own ten
                # points of her. Generation outranks the bond: with his rival
                # the one near-age soul, the redraw would hand the secret to a
                # mother thirty years older (the "always the oldest" complaint,
                # 09-22) — the rival bond is struck instead.
                _rest = [c for c in cands if c.id not in _circle]
                if _rest and _fit(_rest[0]) >= _fit(other) - 10:
                    other = _draw(_rest, random.Random(
                        f"secretpartner-circle:{holder.id}:{trait}"))
                else:
                    _strike_player_bond(realm, other, player_id, relationships_map)
            taken.add(other.id)
            taken.add(holder.id)
            _rng_since = random.Random(f"secretsince:{holder.id}:{trait}")
            years_back = _rng_since.randint(1, 6)
            # max(0, ...) not max(1, ...) — a partner of exactly 16 began this
            # year; max(1) dated the affair to their fifteenth year (2026-09-30).
            years_back = min(years_back,
                             max(0, _sp_age(holder) - LOVER_MIN_AGE),
                             max(0, _sp_age(other) - LOVER_MIN_AGE))
            since_year = START_DATE.year - years_back
            if trait == _ADULTERER and _is_lord:
                # THE MARRIAGE IT BETRAYS STOOD WHEN IT BEGAN (2026-11-22):
                # deeds.intimacy_facts reads 'married_other' on the deed's
                # day, so an affair dated before the wedding is no adultery.
                _floor = _adultery_floor_year(spans, holder, other)
                if _floor is not None and since_year < _floor:
                    since_year = _floor
                    years_back = START_DATE.year - since_year
            # `age_at_since` is the HOLDER's own age in the dealt year, so the
            # memory of the deed can be written to it without a sum the model
            # gets wrong (earth-13: a hayloft at fourteen, dealt 1064 at 17).
            holder.secret_partner = {
                "name": other.name, "id": other.id, "trait": trait,
                "age": _sp_age(other), "gender": other.gender,
                "since": since_year,
                "age_at_since": max(LOVER_MIN_AGE, _sp_age(holder) - years_back),
            }
            other.secret_partner = {
                "name": holder.name, "id": holder.id, "trait": trait,
                "age": _sp_age(holder), "gender": holder.gender,
                "since": since_year,
                "age_at_since": max(LOVER_MIN_AGE, _sp_age(other) - years_back),
            }
            # KIN WORD (2026-09-30). For Incestuous pairs, stamp each record
            # with `is_your`: the gendered kin word for what the PARTNER is to
            # the HOLDER (from the holder's perspective), and vice versa. The
            # enrichment prompt uses this word so the model cannot guess it
            # wrong (e.g. gen.log: "sister" when the graph says "mother").
            # Candidate set for "Incestuous": parent, child, or sibling only
            # (closely_related: parent_map parent/child or shared parent).
            # Non-Incestuous traits carry no kin word (partner is not kin).
            if trait == "Incestuous":
                def _sex_fem(c):
                    return bool(getattr(c, "gender", "") and
                                str(c.gender).upper().startswith("F"))
                _other_fem = _sex_fem(other)
                _holder_fem = _sex_fem(holder)
                _h_parents = parent_map.get(holder.id, [])
                _o_parents = parent_map.get(other.id, [])
                if other.id in _h_parents:
                    # other IS holder's parent
                    _holder_sees = "mother" if _other_fem else "father"
                    _other_sees = "daughter" if _holder_fem else "son"
                elif holder.id in _o_parents:
                    # holder IS other's parent → other is holder's child
                    _holder_sees = "daughter" if _other_fem else "son"
                    _other_sees = "mother" if _holder_fem else "father"
                else:
                    # shared parent → siblings
                    _holder_sees = "sister" if _other_fem else "brother"
                    _other_sees = "sister" if _holder_fem else "brother"
                holder.secret_partner["is_your"] = _holder_sees
                other.secret_partner["is_your"] = _other_sees
            # THE PARTNER CAN WANT IT (round 6): a Heterosexual soul taken for
            # an Against Nature secret is Bisexual from here on — before
            # enrichment, so the sheet and the prose agree with the deed.
            # Never the player (he is never a candidate: `c.id != player_id`).
            # The same for a soul MADE TO FIT an Incestuous or the lord's
            # Adulterer secret (2026-11-22): only the one picked, only now.
            if ((trait == _AGAINST_NATURE and not _inclined_to_same_sex(other))
                    or (trait != _AGAINST_NATURE
                        and not is_sexuality_compatible(other, holder))):
                print(f"      * {other.name} ({other.sexuality}) is made Bisexual: "
                      f"{holder.name}'s {trait} partner")
                other.sexuality = "Bisexual"
                _mb = list(getattr(realm, "made_bisexual", None) or [])
                _mb.append(other.id)
                realm.made_bisexual = _mb
            # THE ADULTERY LAW: either of them wed to a third soul on any day
            # from the year it began to now -> both hold Adulterer.
            _since_day = datetime.date(since_year, 1, 1)
            # (An Adulterer pair is adultery by construction — the holder is
            # wed now — and the partner takes the trait just below.)
            _wed = [x for x, y in ((holder, other), (other, holder))
                    if trait != _ADULTERER
                    and _wed_to_another(spans, x.id, y.id, since=_since_day)]
            if _wed:
                for x, y in ((holder, other), (other, holder)):
                    _law_adulterer(realm, x, y,
                                   f"{trait} with {y.name} while "
                                   f"{' and '.join(w.name for w in _wed)} "
                                   f"{'were' if len(_wed) > 1 else 'was'} wed")
            if (trait == _ADULTERER and _is_lord
                    and not _wed_to_another(spans, holder.id, other.id)):
                # THE UNWED LORD'S AFFAIR (user D3): the marriage is the
                # partner's, so the pair is recorded by the adultery law and
                # both hold the trait through it.
                for x, y in ((holder, other), (other, holder)):
                    _law_adulterer(realm, x, y,
                                   # the wed one is always the partner, never the lord
                                   f"the lord's affair with {other.name}, who is wed")
            if _is_lord and realm is not None:
                # HIS SECRET'S PARTNER IS MET AND WRITTEN (Neon, 11-22): a lover
                # from the liege's court (an unwed lord's married partner, an
                # Against Nature pick) is outside the eager tier, and the forge
                # marks the pair HAS_MET - a met placeholder breaks the Memory
                # Law. The same record force_player_lover makes for a foreign pick.
                # Only a soul he had NOT met (the other court): one of his own
                # hall is already met, written and in his circle.
                _gm = getattr(realm, "gen_met", None)
                if _gm is not None and frozenset((holder.id, other.id)) not in _gm:
                    _gm.add(frozenset((holder.id, other.id)))
                    if getattr(realm, "gen_met_extra", None) is None:
                        realm.gen_met_extra = []
                    if not any(c == other.id for c, _k, _n in realm.gen_met_extra):
                        realm.gen_met_extra.append((other.id, "lover", other.name))
            # EARTH 12 (2026-09-05): the player held Incestuous; partner Basilia
            # was chosen and received secret_partner, but her hidden_traits stayed
            # ['Sterile'] — the partner never received the two-way trait. APPEND,
            # never replace, so the partner keeps every trait the dice rolled.
            _oh = list(getattr(other, "hidden_traits", None) or [])
            if trait not in _oh:
                _oh.append(trait)
                other.hidden_traits = _oh
            pairs.append((holder.id, other.id, trait))
            print(f"      * {trait}: {holder.name} <-> {other.name}")
            if relationships_map is not None:
                _clear_pair_bond_flags(
                    relationships_map, holder.id, other.id,
                    ("rival", "friend") if (player_id and holder.id == player_id)
                    else ("rival",))
            if only:
                return pairs, dropped   # one trait, one holder: nothing more
    if only:
        return pairs, dropped
    realm.secret_pairs = pairs
    return pairs, dropped


def deal_lord_incest_first(realm, player, pp, parent_map, spouse_pairs,
                           relationships_map=None):
    """THE LORD'S INCEST PARTNER, BEFORE HIS LOVER'S CHILD (2026-09-30).

    His Incestuous secret partner is an eligible other parent of a SECRET
    lover's child (db/lover_child.py, incest_partner), so she must exist
    before the child picks — and the full partner pass runs after it. This
    deals the lord's own partner early through the full pass's own code
    (`only=`), and ONLY when this forge makes a secret lover's child
    (lover_child.decide, a pure seeded draw), the lord could father or bear
    one (lord_problem) and Incestuous is his FIRST two-way trait — the one the
    full pass would have dealt him. Every other world — no lover's child, a
    public one, a lord without the trait — calls nothing here and forges
    exactly as before. Returns the pre-dealt triples for the full pass's
    `predealt`, which records the pair in the lord's own place.

    The draw is his own seeded stream (`secretpartner:<id>:Incestuous`), the
    same one the full pass would use; what differs, in these worlds only, is
    the field: no soul an EARLIER holder took is out of it, and the lover's
    child (not yet minted) is not in it — nor can an earlier NPC holder now
    take the lord's partner."""
    if player is None:
        return set()
    plan = _lover_child.decide(pp, player.id)
    if not plan or not plan["secret"] or _lover_child.lord_problem(player):
        return set()
    first = next(iter(_two_way_in_order(getattr(player, "hidden_traits", None))),
                 None)
    if first != _lover_child.INCESTUOUS:
        return set()
    pairs, _ = assign_secret_partners(
        realm, parent_map, spouse_pairs, player_id=player.id,
        relationships_map=relationships_map, only=(player.id, first))
    if pairs:
        print("      * the lord's Incestuous partner is dealt before his "
              "lover's child (she may be its other parent)")
    return set(pairs)


def build_close_kin_map(realm):
    """Parent map for close-kin checks, shared by every pass that needs one.
    Sibling entries carry no parent links of their own, so the incest
    penalty never fired for siblings — they now inherit the anchor's
    parents (or a shared stem token when the parents were never made)."""
    parent_map = {}
    for entry in realm.characters:
        if entry["relation"] in ["Father", "Mother"] and entry["relative_to"]:
            parent_map.setdefault(entry["relative_to"].id, []).append(entry["char"].id)
        elif entry["relation"] == "Child" and entry["relative_to"]:
            parent_map.setdefault(entry["char"].id, []).append(entry["relative_to"].id)
        # THE SECOND PARENT (2026-09-03). A gen child carries the bearing wife
        # (or the other partner) as `gen_coparent_id`, and the lineage lane
        # binds that edge — but this map read the ANCHOR alone, so a mother
        # and her own child were not closely related here and the incest
        # suppression never fired between them.
        _cp = getattr(entry["char"], "gen_coparent_id", None)
        if _cp:
            _have = parent_map.setdefault(entry["char"].id, [])
            if _cp not in _have:
                _have.append(_cp)
    for entry in realm.characters:
        if entry["relation"] == "Sibling" and entry["relative_to"]:
            anchor_id = entry["relative_to"].id
            stems = list(parent_map.get(anchor_id) or [f"stem:{anchor_id}"])
            for sid in (anchor_id, entry["char"].id):
                have = parent_map.setdefault(sid, [])
                have.extend(s for s in stems if s not in have)
    return parent_map


def _gen_parent_links(realm):
    """{child id: [parent ids]} EXACTLY as insert_into_db's lineage lane will
    write IS_PARENT_OF — Father/Mother over their anchor, a Child under its
    anchor plus its `gen_coparent_id`, a Sibling under the anchor's Father and
    Mother entries. Unlike build_close_kin_map there are no stem tokens: this
    is the graph-to-be, for passes that must agree with the graph (the skin
    line). Keep it in step with `_bind_parent_child`'s loop."""
    parents = {}

    def _add(pid, cid):
        have = parents.setdefault(cid, [])
        if pid not in have:
            have.append(pid)

    for entry in realm.characters:
        rel, anchor = entry["relation"], entry["relative_to"]
        if rel in ["Father", "Mother"] and anchor:
            _add(entry["char"].id, anchor.id)
        elif rel == "Child" and anchor:
            _add(anchor.id, entry["char"].id)
            _cp = getattr(entry["char"], "gen_coparent_id", None)
            if _cp:
                _add(_cp, entry["char"].id)
        elif rel == "Sibling" and anchor:
            for p in realm.characters:
                if p["relative_to"] == anchor and p["relation"] in ["Father", "Mother"]:
                    _add(p["char"].id, entry["char"].id)
    return parents


def harmonise_gen_skin(realm):
    """THE HARMONISER at the forge (physique.py — the skin line grew into it:
    anchors, family resemblance, the skin line, reconcile): every soul in the
    realm, over the parent links insert_into_db is about to write, parents
    first. In memory, because the enrichment prose, the attraction matrices
    and the intro all read the sheet long before there is a graph. The
    whole-graph pass after the doctors (harmonise_skin_lines_db) reads the
    same sex, age and PHYSICAL traits, so it is a no-op for every soul settled
    here. Returns how many sheets changed."""
    from db import physique as _phys
    sheets, albino, age_of, info = {}, set(), {}, {}
    for entry in realm.characters:
        c = entry["char"]
        p = _phys.get_physique(getattr(c, "physique", "") or "")
        if p is None:
            continue
        sheets[c.id] = p
        age_of[c.id] = getattr(c, "age", 0) or 0
        info[c.id] = {"sex": getattr(c, "gender", None),
                      "age": getattr(c, "age", None),
                      "traits": list(getattr(c, "physical_traits", None) or [])}
        if "Albino" in (list(getattr(c, "physical_traits", None) or [])
                        + list(getattr(c, "visible_traits", None) or [])):
            albino.add(c.id)
    order = sorted(sheets, key=lambda i: (-age_of[i], i))
    changed = _phys.harmonise_sheets(sheets, _gen_parent_links(realm),
                                     order=order, albino_ids=albino, info=info)
    for entry in realm.characters:
        c = entry["char"]
        if c.id in changed:
            c.physique = json.dumps(sheets[c.id])
    return len(changed)


def mark_identical_twins(realm, lord_id=None):
    """IDENTICAL TWINS at the forge (physique.py, wg-tweaks T4). Every birth
    that made twins or triplets (the `twin_ids` web generate_family stamps —
    one connected cluster is one birth) rolls once per same-sex set; an
    identical follower takes its anchor's look traits (physique.twin_traits)
    and sheet, flagged `twin_anchor` inside the sheet, so every harmoniser
    pass after this (harmonise_gen_skin, the lover's child re-settle, the
    whole-graph pass after insert) keeps it locked to the anchor. Runs once,
    after every sheet is rolled (the lord's wizard sheet included) and before
    the first harmonise. Draws nothing from any existing stream. Returns
    {follower id: anchor id}."""
    from db import physique as _phys
    by_id = {e["char"].id: e["char"] for e in realm.characters}
    seen, groups = set(), []
    for cid in sorted(by_id):
        if cid in seen or not getattr(by_id[cid], "twin_ids", None):
            continue
        group, todo = set(), [cid]
        while todo:
            c = todo.pop()
            if c in group or c not in by_id:
                continue
            group.add(c)
            todo.extend(getattr(by_id[c], "twin_ids", None) or [])
        seen |= group
        if len(group) >= 2:
            groups.append(sorted(group))
    plan = _phys.identical_twin_plan(
        groups, {c: getattr(ch, "gender", None) for c, ch in by_id.items()},
        lord_id)
    from db.vampire import is_vampire as _is_vampire
    for f, a in sorted(plan.items()):
        fc, ac = by_id[f], by_id[a]
        # A VAMPIRE AND A MORTAL are never one body (vampires epic): the
        # vampire's stopped at its turned age and is Strong by its nature,
        # not its birth. The pair is left unlocked — after the plan's own
        # rolls, so no draw moves — and out of the returned map.
        if _is_vampire(getattr(fc, "hidden_traits", None))                 != _is_vampire(getattr(ac, "hidden_traits", None)):
            plan.pop(f, None)
            continue
        p = _phys.get_physique(getattr(fc, "physique", "") or "")
        ap = _phys.get_physique(getattr(ac, "physique", "") or "")
        if p is None or ap is None:
            continue
        fc.physical_traits = _phys.twin_traits(
            list(getattr(ac, "physical_traits", None) or []),
            list(getattr(fc, "physical_traits", None) or []))
        _phys.lock_to_anchor(p, ap, a, fc.physical_traits,
                             list(getattr(ac, "physical_traits", None) or []))
        fc.physique = json.dumps(p)
    return plan


def closely_related(parent_map, id_a, id_b):
    """Parent/child or shared-parent (incl. sibling stem) — the incest test."""
    if id_a in parent_map.get(id_b, []) or id_b in parent_map.get(id_a, []):
        return True
    return bool(set(parent_map.get(id_a, [])) & set(parent_map.get(id_b, [])))


# --- ACQUAINTANCE BEFORE THE GRAPH EXISTS ------------------------------------

def _root_anchor_map(realm, player_id=None):
    """Every entry's ROOT anchor id — which court the soul belongs to.

    Realm entries carry `relative_to` (a CHARACTER, not an id). Follow it up
    until an entry whose role is Player or Liege, or one with no anchor left.
    A courtier hangs off his ruler; the courtier's wife and children hang off
    the courtier; so both resolve to the ruler. Only two courts exist in
    memory at gen time — the player's and the liege's — and when the wizard
    crowns the player a King there is no liege at all.
    """
    by_id = {e["char"].id: e for e in realm.characters}
    roots = {}

    def _root(cid):
        seen = []
        cur = cid
        while True:
            if cur in roots:
                found = roots[cur]
                break
            entry = by_id.get(cur)
            if entry is None or entry.get("role") in ("Player", "Liege"):
                found = cur
                break
            if cur in seen:               # a cycle cannot happen, but a
                found = cur               # forge must never hang on one
                break
            seen.append(cur)
            anchor = entry.get("relative_to")
            nxt = anchor.id if anchor is not None else getattr(
                entry["char"], "council_of", None)
            if not nxt or nxt == cur:
                found = cur
                break
            cur = nxt
        for s in seen:
            roots[s] = found
        roots[cid] = found
        return found

    for cid in list(by_id):
        _root(cid)
    return roots


def build_gen_met(realm, parent_map, spouse_pairs, player_id):
    """Who has met whom BEFORE the graph exists. Returns {frozenset({a, b})}.

    World-gen writes IS_LOVER / IS_RIVAL / IS_FRIEND straight off the opinion
    and attraction matrices, and it writes them BEFORE a single HAS_MET edge
    exists — the realm doctors that mint acquaintance run after the COMMIT.
    Measured on Earth 12 (2026-09-05): the player woke with six rivals, two
    lovers and four friends he had never laid eyes on, and world-wide 32 of
    34 rival edges and 6 of 7 lover edges joined two strangers.

    This mirrors, in memory, the two passes that DO mint acquaintance later:
    `db/acquaintance.ensure_social_fabric_met` — blood, marriage, and the mesh
    of the living who share a roof, with THE LORD DELIBERATELY EXCLUDED from
    that mesh (he earns his acquaintance by hailing someone) — and main.py's
    `[boot]` kin-met. The court cluster below stands in for the roof: every
    entry resolves to one of the realm's two households.

    The graph is then made to AGREE rather than merely being filtered:
    `insert_into_db` calls `ensure_has_met` for every pair it actually bonded,
    so a bond always implies acquaintance and no later sweep can strip one.
    """
    entries = [e for e in realm.characters
               if not getattr(e["char"], "gen_dead", False)]
    chars = [e["char"] for e in entries]
    by_id = {c.id: c for c in chars}
    roots = _root_anchor_map(realm, player_id)
    met = set()

    def _meet(a_id, b_id):
        a, b = by_id.get(a_id), by_id.get(b_id)
        if a is None or b is None or a_id == b_id:
            return
        # A babe in arms has met nobody in any sense a bond can rest on, and
        # the writers gate on both sides anyway.
        if is_infant(getattr(a, "age", None)) or is_infant(getattr(b, "age", None)):
            return
        met.add(frozenset((a_id, b_id)))

    # 1. BLOOD AND MARRIAGE. You have met the people you were born to.
    for i, a in enumerate(chars):
        for b in chars[i + 1:]:
            if closely_related(parent_map, a.id, b.id) or (a.id, b.id) in spouse_pairs:
                _meet(a.id, b.id)

    # 2. A concubine knows the man whose household she was minted into.
    for e in entries:
        if e.get("relation") == "Concubine" and e.get("relative_to") is not None:
            _meet(e["char"].id, e["relative_to"].id)

    # 3. THE COURT CLUSTER — the household mesh, before there are households.
    #    The player is left out of his own court's mesh on purpose (see above).
    clusters = {}
    for c in chars:
        if c.id == player_id:
            continue
        clusters.setdefault(roots.get(c.id, c.id), []).append(c.id)
    for ids in clusters.values():
        for i, a_id in enumerate(ids):
            for b_id in ids[i + 1:]:
                _meet(a_id, b_id)

    # 4. THE PLAYER meets his kin (1 above), his in-laws, his concubines and
    #    his own council — and nobody else at his seat until he hails them.
    if player_id:
        sib_child = {e["char"].id for e in entries
                     if e.get("relation") in ("Sibling", "Child")
                     and e.get("relative_to") is not None
                     and e["relative_to"].id == player_id}
        for e in entries:
            ch = e["char"]
            anchor = e.get("relative_to")
            rel = e.get("relation")
            if rel == "Spouse" and anchor is not None and anchor.id in sib_child:
                _meet(player_id, ch.id)          # a brother's wife, a son's wife
            elif rel == "Concubine" and anchor is not None and anchor.id == player_id:
                _meet(player_id, ch.id)
            if getattr(ch, "council_of", None) == player_id:
                _meet(player_id, ch.id)

    return met


# ---------------------------------------------------------------------------
# THE LORD'S OWN CIRCLE, AND HIS COURT'S REACH ACROSS THE REALM
# ---------------------------------------------------------------------------
# Bonds used to be rolled in `insert_into_db` — AFTER the tier pass and after
# every whole-soul call — so the only bonded souls the intro could paint or
# write were the cross-court shortfall picks. An in-court lover, rival or
# friend who was neither kin nor council stood in the lord's first morning
# with no prose and no face. Choosing the circle HERE, before
# `tier_for_entry`, is what lets the tier override reach it.

# 2 for the trait that doubles it, 0 for the trait that forbids it, else 1.
_BOND_WANT_RULES = {
    "lover": ("Lustful", ("Chaste",)),
    "friend": ("Gregarious", ("Shy",)),
    "rival": (("Wrathful", "Ambitious", "Paranoid"), ("Forgiving",)),
}

# One cross-court friendship or grudge per court soul, six in the realm. The
# floor is |60| MUTUAL — softer than the writers' ±80 because these are the
# best available across two households, not a stranger picked off a list.
COURT_BOND_BUDGET = 6
COURT_BOND_FLOOR = 60


def player_bond_wants(traits):
    """How many of each bond the lord's visible nature asks for."""
    have = {str(t) for t in (traits or [])}
    out = {}
    for kind, (doubles, forbids) in _BOND_WANT_RULES.items():
        doubles = (doubles,) if isinstance(doubles, str) else doubles
        if have & set(doubles):
            out[kind] = 2
        elif have & set(forbids):
            out[kind] = 0
        else:
            out[kind] = 1
    return out


def _set_player_bond_flag(relationships_map, npc_id, player_id, kind):
    """Tell the ENRICHMENT PAYLOAD what the graph is about to say.

    `_build_profile` deals is_rival/is_friend/is_crush into the prompt, and a
    forced bond that never reached this row would be written by the model as
    an ordinary acquaintance while the graph called them lovers. There is no
    `is_lover` key in this row and one is not invented here: `is_crush` is
    the romantic flag the payload has always carried, and every lover pick
    passes `lover_half_eligible` (attraction >= 80) anyway.
    """
    for row in (relationships_map or {}).get(npc_id, []) or []:
        if row["char"].id != player_id:
            continue
        row["met"] = True
        if kind == "rival":
            row["is_rival"] = True
        elif kind == "friend":
            row["is_friend"] = True
        elif kind == "lover":
            row["is_crush"] = True


# NO FORGE LOVER OF THE LORD'S IS PLAIN OR UGLY (user, 2026-09-30: "the
# player's taste should also include excluding homely and ugly (hideous) from
# the selection though. If the player wants to pursue an ugly person in game,
# they can, but that's on them rather than something we do in world gen").
# The physical-trait strings exactly as traits.json deals them. Not a wizard
# taste: it binds with his tastes set or blank.
UNLOVELY_LOOKS = ("Homely", "Hideous")


def _is_unlovely(npc):
    return bool(set(getattr(npc, "physical_traits", None) or []) & set(UNLOVELY_LOOKS))


def _player_lover_matches(realm, npc):
    """THE lover gate on the lord's tastes (user, 2026-09-30: "I don't think a
    lover should be eligible if they don't match the criteria. I'd rather one
    less lover if there really isn't anyone else eligible."). True when she
    meets every taste he SET — body type, hair and age range all bind; one
    left blank is no preference (user, 2026-09-30: "if the player picks
    something, then that is binding, but if they leave it blank, then there
    is no preference") — and is neither Homely nor Hideous, which binds
    whether or not he set any taste (UNLOVELY_LOOKS). Shared by every forge
    site that makes the lord a lover, and by his own scandal partner."""
    if _is_unlovely(npc):
        return False
    _tastes = getattr(realm, "player_tastes", None) or {}
    return _phys_taste.tastes_fit(_tastes, npc)[0] if _tastes else True


def _lord_taste_misses(tastes, c):
    """How far a soul misses the lord's tastes, for a BEST-FIT draw (his
    chosen secret's partner, the "Start with lovers" lover): (tastes missed,
    years outside his age window, 1 if Homely or Hideous else 0)."""
    _age_win = _phys_taste.taste_age_range(tastes) if tastes else None
    _set_count = (sum(1 for k in ("body_type", "hair") if k in (tastes or {}))
                  + (1 if _age_win is not None else 0))
    _sc = _phys_taste.tastes_fit(tastes, c)[1] if tastes else 0
    _cage = getattr(c, "age", None)
    if _age_win is not None and _cage is not None:
        _ov = max(0, _age_win[0] - _cage, _cage - _age_win[1])
    else:
        _ov = 0
    return _set_count - _sc, _ov, int(_is_unlovely(c))


def _organic_player_lovers(realm, attracted, limit):
    """The organic pass's pick of the lord's lovers from `attracted` (souls
    already drawn to him and free), at most `limit` of them.

    THE LORD'S LOVER GATE (`_player_lover_matches`: his set tastes, appearance
    M5 and a GATE since the user's rule of 2026-09-30, "I'd rather one less
    lover if there really isn't anyone else eligible"; and never a Homely or
    Hideous soul). ONLY those it passes may be taken, sampled to the cap with
    one `random.sample` on the global rng; none -> no organic lover at all. A
    blank-tasted lord with nobody plain or ugly in `attracted` samples exactly
    the list he always did."""
    attracted = [c for c in attracted if _player_lover_matches(realm, c)]
    if len(attracted) > limit:
        return random.sample(attracted, limit)
    return list(attracted)


def _player_lover_rank(realm, player, npc):
    """THE lover rank: the warmest attraction to the lord, then the id. Every
    soul the callers rank has already passed `_player_lover_matches`. Shared
    by `assign_player_bonds` and `force_player_lover`."""
    return (-getattr(npc, "attractions", {}).get(player.id, 0), npc.id)


def force_player_lover(realm, player, chars, relationships_map, eligible,
                       make_fit=False, best_fit=False):
    """The lover's child was ASKED FOR (the wizard book, B2) and fate rolled
    the lord no lover: bond the best-ranked soul `eligible` accepts, the way
    `assign_player_bonds` bonds a lover — his own hall first, then a noble of
    the other court (declared met), recorded in `realm.player_bonds` so the
    IS_LOVER writer, the eager tier and the intro all see it, and the
    enrichment row flagged. No attraction gate (that is what found nobody);
    instead the lover's attraction and opinion toward him are floored to the
    lover rule (`lover_half_eligible`), as `write_secret_pair_edges` floors a
    dealt affair, so the graph does not call a stranger-at-heart his lover.
    His lover gate holds here too (`_player_lover_matches`, 2026-09-30): a
    soul who misses a taste he set, or who is Homely or Hideous, is never
    forced on him, and when that leaves nobody the child goes, with the
    reason printed. Returns the soul, or None.

    THE ADULTERY LAW (round 5): this lover is the PLAYER's choice (the wizard
    asked for a lover's child), so it is never dropped for it — when either
    of them is married to a third soul on START_DATE, BOTH are given
    Adulterer (_law_adulterer). Never one of his own spouses.

    "START WITH LOVERS" (the wizard's Past loves, user D5, 2026-11-22) asks
    for more, and only when the pick above finds nobody: `best_fit` — his
    tastes become a preference (fewest missed, `_lord_taste_misses`);
    `make_fit` — a soul HE is drawn to who is not drawn back (never Asexual)
    may be taken, mutual souls first, and is made Bisexual (realm
    .made_bisexual). Both False (the lover's child): exactly as before."""
    spoken = {c for c, _k, _n in (getattr(realm, "player_bonds", None) or [])}
    roots = _root_anchor_map(realm, player.id)
    _spans = forge_marriage_spans(realm)
    pool = [c for c in chars
            if c.id != player.id and c.id not in spoken
            and not _ever_spouses(_spans, player.id, c.id)
            and not getattr(c, "gen_dead", False)
            and not is_infant(getattr(c, "age", None))
            and _sp_age(c) >= LOVER_MIN_AGE
            and not getattr(c, "secret_partner", None)
            and is_sexuality_compatible(player, c)
            and is_sexuality_compatible(c, player)
            and eligible(c)]
    met = getattr(realm, "gen_met", None) or set()
    in_court_all = [c for c in pool if frozenset((player.id, c.id)) in met]
    foreign_all = [c for c in pool
                   if frozenset((player.id, c.id)) not in met
                   and roots.get(c.id) != player.id
                   and getattr(c, "is_noble", False)]
    in_court = sorted([c for c in in_court_all if _player_lover_matches(realm, c)],
                      key=lambda c: _player_lover_rank(realm, player, c))
    foreign = sorted([c for c in foreign_all if _player_lover_matches(realm, c)],
                     key=lambda c: _player_lover_rank(realm, player, c))
    pick = (in_court or foreign or [None])[0]
    if pick is None and (make_fit or best_fit):
        _wide = list(in_court_all) + list(foreign_all)
        if make_fit:
            _seen = {c.id for c in _wide}
            for c in chars:
                if (c.id in _seen or c.id == player.id or c.id in spoken
                        or _ever_spouses(_spans, player.id, c.id)
                        or getattr(c, "gen_dead", False)
                        or is_infant(getattr(c, "age", None))
                        or _sp_age(c) < LOVER_MIN_AGE
                        or getattr(c, "secret_partner", None)
                        or not is_sexuality_compatible(player, c)
                        or (getattr(c, "sexuality", "") or "").startswith("Asexual")
                        or not eligible(c)):
                    continue
                if (frozenset((player.id, c.id)) in met
                        or (roots.get(c.id) != player.id and getattr(c, "is_noble", False))):
                    _wide.append(c)
        _tastes = getattr(realm, "player_tastes", None) or {}

        def _wide_key(c):
            _ok = _player_lover_matches(realm, c)
            return ((0 if _ok else 1),
                    (_lord_taste_misses(_tastes, c) if not _ok else (0, 0, 0)),
                    (0 if is_sexuality_compatible(c, player) else 1),
                    (0 if frozenset((player.id, c.id)) in met else 1),
                    _player_lover_rank(realm, player, c))
        _wide = sorted((c for c in _wide
                        if best_fit or _player_lover_matches(realm, c)), key=_wide_key)
        if _wide:
            pick = _wide[0]
            in_court = [pick] if frozenset((player.id, pick.id)) in met else []
            if not _player_lover_matches(realm, pick):
                print(f"[lover] no soul fits the lord's tastes - best fit "
                      f"{pick.name} ({_lord_taste_misses(_tastes, pick)[0]} "
                      f"taste(s) missed)")
            if not is_sexuality_compatible(pick, player):
                print(f"      * {pick.name} ({pick.sexuality}) is made Bisexual: "
                      f"the lord's lover")
                pick.sexuality = "Bisexual"
                realm.made_bisexual = list(getattr(realm, "made_bisexual", None)
                                           or []) + [pick.id]
    if pick is None:
        if in_court_all or foreign_all:
            print(f"[lover_child] {len(in_court_all) + len(foreign_all)} soul(s) "
                  f"could have been the lord's lover, but none fits his tastes "
                  f"{realm.player_tastes} (or each is Homely or Hideous) — no "
                  f"lover is forced on him")
        return None
    if not in_court:
        realm.gen_met.add(frozenset((player.id, pick.id)))
        if getattr(realm, "gen_met_extra", None) is None:
            realm.gen_met_extra = []
        realm.gen_met_extra.append((pick.id, "lover", pick.name))
    pick.attractions[player.id] = max(pick.attractions.get(player.id, 0), 80)
    pick.opinions[player.id] = max(pick.opinions.get(player.id, 0),
                                   LOVER_MIN_OPINION)
    for row in (relationships_map or {}).get(pick.id, []) or []:
        if row["char"].id == player.id:
            row["attraction"] = pick.attractions[player.id]
            row["opinion"] = pick.opinions[player.id]
    if getattr(realm, "player_bonds", None) is None:
        realm.player_bonds = []
    realm.player_bonds.append((pick.id, "lover", pick.name))
    _set_player_bond_flag(relationships_map, pick.id, player.id, "lover")
    print(f"      * lover {'across courts' if not in_court else 'at his own seat'}"
          f" ({'Start with lovers' if (make_fit or best_fit) else 'for the lover' + chr(39) + 's child asked for'}): {pick.name}")
    _wed = [x for x, y in ((player, pick), (pick, player))
            if _wed_to_another(_spans, x.id, y.id)]
    if _wed:
        for x, y in ((player, pick), (pick, player)):
            _law_adulterer(realm, x, y,
                           f"the lord's lover (asked for) with {y.name} while "
                           f"{' and '.join(w.name for w in _wed)} "
                           f"{'are' if len(_wed) > 1 else 'is'} wed",
                           mark_held=False)
        # THE LOVER'S SECRET IS ABOUT THE LORD (user, round 7): the law made
        # this an adultery, so the lover is anchored to him in the shape
        # assign_secret_partners writes — her written secret names him, the
        # partner pass deals her no second affair and takes her for nobody
        # else's. The year it began is her own seeded draw (that pass's
        # `secretsince` stream), moved back before the child's conceiving by
        # anchor_wizard_lover once the child exists. The lord's own path is
        # untouched but for `law_lover`: an Adulterer the law GAVE him is
        # written on this pair's own deed, so the two sides are one deed.
        _rng_since = random.Random(f"secretsince:{pick.id}:{_ADULTERER}")
        _back = min(_rng_since.randint(1, 6),
                    max(0, _sp_age(pick) - LOVER_MIN_AGE),
                    max(0, _sp_age(player) - LOVER_MIN_AGE))
        _since = START_DATE.year - _back
        if make_fit or best_fit:
            # Start with lovers (not the lover's child, whose year
            # anchor_wizard_lover moves): the betrayed marriage stood when the
            # affair began, so the deed reads 'married_other' (Neon 11-22).
            _floor = _adultery_floor_year(_spans, player, pick)
            if _floor is not None and _since < _floor:
                _since = _floor
                _back = START_DATE.year - _since
        pick.secret_partner = {
            "name": player.name, "id": player.id, "trait": _ADULTERER,
            "age": _sp_age(player), "gender": player.gender,
            "since": _since,
            "age_at_since": max(LOVER_MIN_AGE, _sp_age(pick) - _back),
        }
        try:
            from db import past_dealer as _pd_kin
            _kw = _pd_kin._kin_word(pick, player, _gen_parent_links(realm), realm)
        except Exception:
            _kw = ""
        if _kw:
            pick.secret_partner["is_your"] = _kw
        if (getattr(realm, "law_adulterers", None) or {}).get(player.id) == pick.id:
            player.law_lover = {"id": pick.id, "since": _since}
        print(f"      * {pick.name}'s secret is the lord: an affair since {_since}")
    return pick


def start_with_lover(realm, player, chars, relationships_map, related,
                     secrets_settled=False):
    """"START WITH LOVERS" (user D5, 2026-11-22): the lord begins with at
    least one live lover. When fate gave him none, `force_player_lover`
    bonds one — never close kin, a spouse or a concubine (`related`, run
    _pipeline's `_lc_related`), a LAWFUL pair first (neither wed to a third
    soul) so an unwed lord is not needlessly made an Adulterer, then any;
    his tastes a preference and a soul he is drawn to made to fit when
    nobody else will do. An Asexual or under-age lord is given nobody.
    Returns the lover, or None."""
    if player is None:
        return None
    if any(k == "lover" for _c, k, _n in (getattr(realm, "player_bonds", None) or [])):
        return None
    # A two-way secret he CHOSE brings its own partner (assign_secret_partners,
    # later in the pipeline): a forced lover here could become a second affair
    # whose secret_partner points at him while his own points elsewhere (the
    # v2 builder's blocker 1, 11-22). His secret's partner is the lover.
    _pcs = getattr(realm, "player_chosen_secrets", None)
    _chosen = {t for t in (getattr(player, "hidden_traits", None) or [])
               if t in _TWO_WAY_ORDER and (_pcs is None or t in _pcs)}
    if _chosen and not secrets_settled:
        print(f"[lover] Start with lovers: the lord's chosen secret "
              f"({', '.join(sorted(_chosen))}) brings his lover - none forced")
        return None
    if ((getattr(player, "sexuality", "") or "").startswith("Asexual")
            or _sp_age(player) < LOVER_MIN_AGE):
        print("[lover] Start with lovers: the lord takes no lover "
              "(Asexual or under age) - nobody is forced on him")
        return None
    _spans = forge_marriage_spans(realm)
    for _lawful in (True, False):
        pick = force_player_lover(
            realm, player, chars, relationships_map,
            lambda c, _l=_lawful: (not related(player.id, c.id)
                                   and (not _l or live_pair_lawful(_spans, player, c))),
            make_fit=True, best_fit=True)
        if pick is not None:
            print(f"[lover] Start with lovers: {pick.name}"
                  f"{'' if _lawful else ' (an affair: a marriage stands)'}")
            return pick
    print("[lover] Start with lovers: nobody in the realm can be the lord's "
          "lover - none")
    return None


def anchor_wizard_lover(player, lover, child):
    """The asked-for lover's secret began before the child it bore: her
    secret_partner's `since` (and the lord's `law_lover` year) moved back to
    the year the child was got, when the dealt year falls after it."""
    sp = getattr(lover, "secret_partner", None) or {}
    dob = getattr(child, "dob", None)
    if sp.get("id") != getattr(player, "id", None) or dob is None:
        return False
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    got = (dob - datetime.timedelta(days=280)).year
    if int(sp.get("since") or 0) <= got:
        return False
    back = START_DATE.year - got
    sp["since"] = got
    sp["age_at_since"] = max(LOVER_MIN_AGE, _sp_age(lover) - back)
    ll = getattr(player, "law_lover", None)
    if isinstance(ll, dict) and ll.get("id") == lover.id:
        ll["since"] = got
    return True


def assign_player_bonds(realm, player, chars, relationships_map):
    """The lord's lovers, friends and rivals — chosen before anyone is written.

    Replaces the old cross-court SHORTFALL block, which only ever went
    looking when the lord's own hall had produced nothing at ±80. Two things
    are different and both are the point:

      * an IN-COURT soul is a candidate on the same footing as a foreign one,
        and is preferred, so the record names the people he actually lives
        beside;
      * the floors are ±50 for friend and rival (attraction and
        `lover_half_eligible` unchanged for a lover). A FORCED bond is the
        best available, not a stranger — the writers' ±80 still governs every
        bond that forms on its own.

    Wants are the MINIMUM the forge fills and the CAP of this forced fill;
    the organic pass in `insert_into_db` still adds beyond them.

    Records `realm.player_bonds = [(cid, kind, name)]`, declares every pick
    MET (a bond is never written between strangers), and appends the foreign
    picks to `realm.gen_met_extra` so they are named in both directions and
    join the intro cast exactly as before.
    """
    realm.player_bonds = []
    if player is None:
        return realm.player_bonds
    if not hasattr(realm, "gen_met_extra") or realm.gen_met_extra is None:
        realm.gen_met_extra = []
    roots = _root_anchor_map(realm, player.id)
    wants = player_bond_wants(getattr(player, "visible_traits", []) or [])
    if getattr(realm, "romantic_past", "fate") == "none":
        # "NO LOVERS" (the wizard's Past loves, user D5): no starting lover.
        wants["lover"] = 0
    # THE ADULTERY LAW (round 5): fate's lover for the lord is never a pair
    # where either is married to a third soul unless both already hold
    # Adulterer, and never his own spouse (live_pair_lawful). This pass
    # finds a lover; it does not make one, so an unlawful one is not formed.
    _spans = forge_marriage_spans(realm)

    pool = [c for c in chars
            if c.id != player.id
            and not getattr(c, "gen_dead", False)
            and not is_infant(getattr(c, "age", None))]
    foreign = [c for c in pool
               if roots.get(c.id) != player.id and getattr(c, "is_noble", False)]

    def _qualifies(npc, kind):
        """The rule for this kind, one soul at a time."""
        a = getattr(npc, "attractions", {}).get(player.id, 0)
        o = getattr(npc, "opinions", {}).get(player.id, 0)
        if kind == "lover":
            # UNTOUCHED: 16+ on both sides, drawn to him, and not past
            # forgiving — plus both directions of the sexuality rule.
            # THE LORD'S TASTES ARE A GATE, in both stages (user, 2026-09-30:
            # "I'd rather one less lover if there really isn't anyone else
            # eligible" — a 20-year-old count with tastes 18-36 had been
            # handed a 47-year-old Volkhv because nobody better was drawn to
            # him). Every taste he SET binds — body type, hair, age range —
            # and nobody Homely or Hideous is his lover, tastes or none
            # (`_player_lover_matches`). Blank tastes let everyone else
            # through, so today's picks.
            return (lover_half_eligible(npc, player, a, o)
                    and is_sexuality_compatible(player, npc)
                    and is_sexuality_compatible(npc, player)
                    and _player_lover_matches(realm, npc)
                    and live_pair_lawful(_spans, player, npc))
        if kind == "friend":
            return o >= 50
        return o <= -50

    def _rank(npc, kind):
        if kind == "lover":
            return _player_lover_rank(realm, player, npc)
        o = getattr(npc, "opinions", {}).get(player.id, 0)
        return ((-o if kind == "friend" else o), npc.id)

    def _free(npc, kind):
        """A soul is in exactly one of the lord's bonds, and a soul already
        standing at the far end of somebody's SECRET is not free to be his
        lover — the same `taken` rule assign_secret_partners keeps, so the
        two passes can never name the same person for two affairs."""
        if npc.id in spoken:
            return False
        if kind == "lover" and getattr(npc, "secret_partner", None):
            return False
        return True

    spoken = set()
    for kind in ("lover", "friend", "rival"):
        want = int(wants.get(kind, 0))
        if want <= 0:
            continue
        # The seed string is the OLD one on purpose: a world re-forged from
        # the same recipe deals the same souls across the courts.
        rng = random.Random(f"crosscourt:{player.id}:{kind}")
        picked = []

        # (i) HIS OWN HALL FIRST — souls he has already met.
        in_court = sorted([c for c in pool
                           if _free(c, kind)
                           and frozenset((player.id, c.id)) in realm.gen_met
                           and _qualifies(c, kind)],
                          key=lambda c: _rank(c, kind))
        # ...AND, FOR A LOVER, THE REST OF HIS OWN SEAT'S HOUSEHOLD (user,
        # 2026-10-18: the lord's starting lover was "quite often" a servant,
        # because the wives, husbands and grown children of his courtiers and
        # officers lived under his roof yet were in NEITHER stage: not met —
        # `build_gen_met` keeps the lord out of his court's mesh on purpose —
        # and not foreign, `_root_anchor_map` rooting them at him). They are
        # scored by the very matrices the rest are, judged by the very same
        # `_qualifies` (threshold, sexuality, tastes) and ranked beside the
        # souls he has met; no rule is loosened. One chosen is declared MET
        # below, exactly as the servant lover and a foreign pick are, so the
        # forge writes her as his lover, names her both ways and — her tier
        # forced eager from `player_bonds` — has her written.
        household = []
        if kind == "lover":
            household = [c for c in pool
                         if _free(c, kind)
                         and roots.get(c.id) == player.id
                         and frozenset((player.id, c.id)) not in realm.gen_met
                         and _qualifies(c, kind)]
        in_court = sorted(in_court + household, key=lambda c: _rank(c, kind))
        _household_ids = {c.id for c in household}
        for c in in_court:
            if len(picked) >= want:
                break
            if c.id in _household_ids:
                realm.gen_met.add(frozenset((player.id, c.id)))
                print(f"      * {c.name} of his own household is met at the forge "
                      f"(a candidate lover who cleared the bar)")
            picked.append((c, False))
            spoken.add(c.id)

        # (ii) THEN THE OTHER COURT, declared met. A noble of the liege's
        #      household the lord has stood in a hall with at some feast.
        if len(picked) < want:
            if not foreign:
                print(f"      * no other court in the realm to draw a {kind} from")
            else:
                cands = sorted([c for c in foreign
                                if _free(c, kind)
                                and frozenset((player.id, c.id)) not in realm.gen_met
                                and _qualifies(c, kind)],
                               key=lambda c: _rank(c, kind))
                while len(picked) < want and cands:
                    # Every lover candidate here already meets his tastes
                    # (`_qualifies`), so the draw among the three best needs
                    # no second look at them.
                    _top = cands[:3]
                    pick = _top[0] if len(_top) == 1 else rng.choice(_top)
                    cands.remove(pick)
                    realm.gen_met.add(frozenset((player.id, pick.id)))
                    realm.gen_met_extra.append((pick.id, kind, pick.name))
                    picked.append((pick, True))
                    spoken.add(pick.id)

        for c, across in picked:
            realm.player_bonds.append((c.id, kind, c.name))
            _set_player_bond_flag(relationships_map, c.id, player.id, kind)
            where = "across courts" if across else "at his own seat"
            print(f"      * {kind} {where}: {c.name}")

    if not realm.player_bonds:
        print("      * the lord's circle stays as the dice left it")
    return realm.player_bonds


# ---------------------------------------------------------------------------
# A SPRINKLING OF ACQUAINTANCES (user, 2026-10-18: "the lord should get a
# random sprinkling of more people who he has met in his own castle at first.
# Not everyone, but more."). `build_gen_met` leaves the lord out of his
# court's mesh on purpose — he meets his kin, his in-laws, his concubines and
# his council, and nobody else at his seat until he hails them — which left a
# lord who woke knowing a handful of faces in a keep full of strangers. A few
# of the adults beneath his roof are declared known to him at the forge.
LORD_ACQUAINT_SHARE = 0.15
LORD_ACQUAINT_CAP = 8
# A FLOOR, so the sprinkle is felt (bug inbox 10-20: "I don't think I know
# anyone extra"). At 15% a keep of 11 unmet adults gave 2, and the bonds then
# drew the lord's Friend from those 2, leaving one stranger he knew. The bonds
# still choose among these (they run after); the floor leaves some over.
LORD_ACQUAINT_MIN = 4


def sprinkle_lord_acquaintances(realm, player, chars):
    """The adults of the lord's OWN keep he has not met (not his kin, in-laws,
    concubines or council, who are met already): each is met with chance
    `LORD_ACQUAINT_SHARE`, at least `LORD_ACQUAINT_MIN` (where the keep holds
    so many) and at most `LORD_ACQUAINT_CAP` of them. Declares the
    pair met in `realm.gen_met` and records `realm.gen_lord_acquaintances =
    [(cid, name)]`.

    MEMORY LAW: a met soul must be a WRITTEN one (acquaintance.ensure_has_met
    queues a thin soul's enrichment the moment HAS_MET forms; the idle league
    admits written souls only). So `insert_into_db` forces every soul here
    eager (written at world-gen, like a bonded soul) and marks HAS_MET + the
    name both ways. None is ever left a met placeholder. Each costs ONE
    whole-soul enrichment call, so at most `LORD_ACQUAINT_CAP` more.

    Every draw is on the lord's own seeded stream (`lordsprinkle:<id>`), so
    the global rng is never touched and a world whose keep holds nobody to
    meet forges exactly as before. Runs BEFORE `assign_player_bonds`: an
    acquaintance is then a candidate lover, friend or rival like any soul he
    has met. Returns the souls."""
    realm.gen_lord_acquaintances = []
    if player is None:
        return []
    if getattr(realm, "gen_met", None) is None:
        realm.gen_met = set()
    roots = _root_anchor_map(realm, player.id)
    keep = sorted([c for c in chars
                   if c.id != player.id
                   and roots.get(c.id) == player.id
                   and not getattr(c, "gen_dead", False)
                   and (getattr(c, "age", None) or 0) >= ADULT_AGE
                   and frozenset((player.id, c.id)) not in realm.gen_met],
                  key=lambda c: c.id)
    rng = random.Random(f"lordsprinkle:{player.id}")
    picked = [c for c in keep if rng.random() < LORD_ACQUAINT_SHARE]
    want = min(len(keep), LORD_ACQUAINT_MIN)
    if len(picked) < want:
        chosen = {c.id for c in picked}
        rest = [c for c in keep if c.id not in chosen]
        picked += rng.sample(rest, want - len(picked))
        picked.sort(key=lambda c: c.id)
    if len(picked) > LORD_ACQUAINT_CAP:
        picked = rng.sample(picked, LORD_ACQUAINT_CAP)
        picked.sort(key=lambda c: c.id)
    for c in picked:
        realm.gen_met.add(frozenset((player.id, c.id)))
        realm.gen_lord_acquaintances.append((c.id, c.name))
    print(f"      * {len(picked)} of {len(keep)} unmet adult(s) of his own keep "
          f"are known to the lord at the start"
          + (": " + "; ".join(c.name for c in picked) if picked else ""))
    return picked


# ---------------------------------------------------------------------------
# THE SERVANT LOVER (user, 2026-09-30): "if, by the end of lover selection,
# there isn't enough lovers that have been picked from the organic options
# (normal 1, lustful 2, not including forced lovers), then do a 50% roll for
# a servant lover. That way, it's not in every game, but it may pop up
# sometimes." — and "If there really were no other picks, do 2 servants for
# a lustful player." — and "always make this servant either comely (60%) or
# beautiful (40%)". The servant is in the lover's-child pool like any rolled
# lover (db/lover_child.py).
#
# WHEN: right after `assign_player_bonds`, before the lover's child. Every
# soul the organic pass in insert_into_db can take already cleared stage (i)
# of assign_player_bonds (met, the lover rule, the lover gate), so a
# shortfall is known here — the one exception is the organic pass's
# ONE-direction sexuality check (a soul whose own sexuality refuses the lord,
# which stage (i) refuses too).
#
# Every draw is on a seeded stream of the lord's own; the global rng is saved
# and restored around each mint, so a world whose roll does not fire — or
# does not happen at all — forges exactly as before.
SERVANT_LOVER_CHANCE = 0.5
SERVANT_LOVER_LOOKS = (("Comely", 0.6), ("Beautiful/Handsome", 0.4))
# The flag on the soul: the lover's child's pool (db/lover_child.py, which
# owns the string) and the forge's anchor pass (insert_into_db) read it.
SERVANT_LOVER_FLAG = _lover_child.SERVANT_LOVER_FLAG
_LOOKS_GROUP = ("Beautiful/Handsome", "Comely", "Homely", "Hideous")
_SERVANT_RANKS = ("low", "skilled")
# Around the lord when he set no age taste: at least 16, no more than twenty
# years younger or eight older — inside the lover's child's window either way
# (a mother no more than 29 years older than the father, a father no more
# than 29 years younger than the mother; lover_child.child_window).
_SERVANT_AGE_BELOW, _SERVANT_AGE_ABOVE = 20, 8


def servant_lover_shortfall(realm, player):
    """(missing, wants, genuine): the lovers the lord's nature asks for
    (`player_bond_wants`: 1, Lustful 2, Chaste 0) against those
    `assign_player_bonds` just recorded. Nothing forced is counted —
    `force_player_lover` runs later, for the lover's child."""
    wants = int(player_bond_wants(getattr(player, "visible_traits", []) or []).get("lover", 0))
    genuine = sum(1 for _c, k, _n in (getattr(realm, "player_bonds", None) or [])
                  if k == "lover")
    return max(0, wants - genuine), wants, genuine


def _servant_sex(player, rng):
    """The servant's sex, per the lord's sexuality: Homosexual -> his own,
    Bisexual -> a seeded coin, anything else -> the other."""
    own = player.gender
    other = "Female" if own == "Male" else "Male"
    sx = getattr(player, "sexuality", "") or ""
    if sx == "Homosexual":
        return own
    if sx == "Bisexual":
        return rng.choice([own, other])
    return other


def _servant_age(player, tastes, sex, rng):
    """In his age taste when he set one (at least 16, an open top capped at
    60 like a generated consort's), else within the band around him — held,
    where the band allows, inside what the lover's child needs."""
    lord = int(getattr(player, "age", 30) or 30)
    win = _phys_taste.taste_age_range(tastes) if tastes else None
    if win:
        lo = max(LOVER_MIN_AGE, win[0])
        hi = max(lo, min(win[1], max(lo, 60)))
    else:
        lo = max(LOVER_MIN_AGE, lord - _SERVANT_AGE_BELOW)
        hi = max(lo, lord + _SERVANT_AGE_ABOVE)
    if sex != player.gender:
        # lover_child.child_window: a mother at most 29 years older than
        # the father. Kept only when it leaves some age in his window.
        if sex == "Female":
            flo, fhi = lo, min(hi, lord + 29)
        else:
            flo, fhi = max(lo, lord - 29), hi
        if flo <= fhi:
            lo, hi = flo, fhi
    return rng.randint(lo, hi)


def _servant_post(player, sex, age, rng, taken):
    """(role_key, title): a household post of the lord's keep that
    `household_generator.ensure_castle_household` fills by quota (a low or
    skilled rank with a head at his tier), weighted by how often that post
    goes to this sex, and one no other servant lover holds. The tier is his
    title's (castle_tier.TIER_BY_TITLE); a keep named "Castle" is one higher,
    and every such quota only grows with the tier."""
    from db.castle_tier import TIER_BY_TITLE
    from db.household_generator import ROLE_CATALOG, role_key_of
    tier = TIER_BY_TITLE.get(getattr(player, "title_tier", None) or "", 1)
    fem = sex == "Female"
    base = []
    for key, spec in ROLE_CATALOG.items():
        if spec["rank"] not in _SERVANT_RANKS or key in taken:
            continue
        if spec["counts"][tier - 1] <= 0 or spec["age"][1] < LOVER_MIN_AGE:
            continue
        w = spec["gender"] if fem else 1.0 - spec["gender"]
        if w <= 0:
            continue
        if role_key_of([spec["title"]]) != key:
            continue    # a title the staffing pass would not count as this post
        base.append((key, spec, w))
    fits = [b for b in base if b[1]["age"][0] <= age <= b[1]["age"][1]]
    pool = fits or base
    if not pool:
        return None
    total = sum(w for _k, _s, w in pool)
    x = rng.random() * total
    for key, spec, w in pool:
        x -= w
        if x < 0:
            return key, spec["title"]
    return pool[-1][0], pool[-1][1]["title"]


def _shape_servant(soul, sex, age, looks, tastes, keep_marks=True):
    """The servant's looks and body: `looks` replaces any looks trait the dice
    gave (Comely/Beautiful/Homely/Hideous), the rest of the physical traits
    stay (all of them dropped when `keep_marks` is False); the sheet is rolled
    again for them, as a sibling's is when the blood changes a trait, and then
    takes the lord's tastes as PICKS exactly as a generated consort does
    (generate_family's `_taste_shape`). Returns the refused picks."""
    from db.generator import forge_vampire
    from db.physique import roll_physique
    marks = [t for t in (soul.physical_traits or []) if t not in _LOOKS_GROUP] if keep_marks else []
    soul.physical_traits = [looks] + marks
    soul.physique = json.dumps(roll_physique(soul.id, sex, age, soul.physical_traits,
                                             visible_traits=soul.visible_traits))
    forge_vampire(soul, age, sex)
    picks = _phys_taste.taste_picks(tastes, soul.id) if tastes else {}
    sheet = _phys_taste.get_physique(getattr(soul, "physique", "") or "")
    if not picks or sheet is None:
        return []
    refused = _phys_taste.apply_picks(sheet, picks, sex, age,
                                      list(soul.physical_traits or []), cid=soul.id)
    sheet[_phys_taste.TASTE_DEALT_KEY] = True
    soul.physique = json.dumps(sheet)
    return refused


def mint_servant_lover(realm, player, n, taken_posts):
    """ONE servant lover, minted but not yet in the realm: (soul, post key,
    looks, post title), or None when no post fits. Every draw is on
    `servantlover:mint:<player id>:<n>`, and generate_character's own dice
    on `servantlover:soul:<player id>:<n>` with the global rng saved and
    restored around it — no other soul's roll moves."""
    from db.generator import _scandal_fits, generate_character
    tastes = getattr(realm, "player_tastes", None) or {}
    rng = random.Random(f"servantlover:mint:{player.id}:{n}")
    sex = _servant_sex(player, rng)
    age = _servant_age(player, tastes, sex, rng)
    post = _servant_post(player, sex, age, rng, taken_posts)
    if post is None:
        return None
    key, title = post
    (comely, p_comely), (beautiful, _p) = SERVANT_LOVER_LOOKS
    looks = comely if rng.random() < p_comely else beautiful
    _state = random.getstate()
    try:
        random.seed(f"servantlover:soul:{player.id}:{n}")
        soul = generate_character(f"Player's {title}", age, sex, None,
                                  is_noble=False, current_date=START_DATE)
        # Drawn to him, and able to be: his own sexuality already chose her
        # sex; hers is held to it (a Bisexual roll stands), and a scandal
        # the new sexuality could not hold goes with the old one.
        if sex == player.gender:
            if soul.sexuality not in ("Homosexual", "Bisexual"):
                soul.sexuality = "Homosexual"
        elif soul.sexuality not in ("Heterosexual", "Bisexual"):
            soul.sexuality = "Heterosexual"
        soul.hidden_traits = [t for t in (soul.hidden_traits or [])
                              if _scandal_fits(t, soul)]
        refused = _shape_servant(soul, sex, age, looks, tastes)
        if refused and not _player_lover_matches(realm, soul):
            # A mark of hers (an Albino's white hair, say) refused a taste he
            # set: the taste binds, so the mark goes.
            _shape_servant(soul, sex, age, looks, tastes, keep_marks=False)
    finally:
        random.setstate(_state)
    soul.religion_id = player.religion_id
    soul.roles = ["Resident", "Household"]
    setattr(soul, SERVANT_LOVER_FLAG, True)
    soul.gen_servant_post = key
    if not (_player_lover_matches(realm, soul)
            and is_sexuality_compatible(player, soul)
            and is_sexuality_compatible(soul, player)
            and _sp_age(soul) >= LOVER_MIN_AGE):
        raise AssertionError(f"servant lover {soul.id} fails the lord's lover rule "
                             f"({sex} {age} {soul.sexuality} {soul.physical_traits})")
    return soul, key, looks, title


def assign_servant_lovers(realm, player, relationships_map, settle, unsettle=None):
    """THE SERVANT LOVER ROLL (see above). When the lord found fewer lovers
    than his nature asks for, ONE 50% roll on `servantlover:<player id>`
    decides whether servant lovers come at all; on success, one per missing
    lover (a Lustful lord with none gets two, one who found one gets one, any
    other lord at most one), each in a different post.

    Each servant is a commoner of his household: `relative_to` the lord with
    NO relation (the forge's own shape for his retinue — not kin, so no kin
    map, lineage or naming pass reads one), a catalog household post as the
    role, his faith. `settle(soul, web_seed)` runs the soul through the
    passes it arrived after (run_pipeline's `_settle_late_soul`). Then the
    soul is bonded as the lord's lover exactly as `force_player_lover` bonds
    one: declared met, attraction floored to 80 and opinion to
    LOVER_MIN_OPINION toward him, recorded in `realm.player_bonds` (the
    IS_LOVER writer, the eager tier, the intro cast and the lover's child all
    read it), the enrichment row flagged. Returns the souls."""
    if player is None:
        return []
    if getattr(realm, "romantic_past", "fate") == "none":
        print("[bonds] no servant roll (Past loves: no lovers)")
        return []
    missing, wants, genuine = servant_lover_shortfall(realm, player)
    if missing <= 0:
        return []
    if (getattr(player, "sexuality", "") or "").startswith("Asexual") \
            or _sp_age(player) < LOVER_MIN_AGE:
        print(f"[bonds] {genuine} of {wants} lover(s) found; no servant roll "
              f"(the lord takes no lover)")
        return []
    # THE ADULTERY LAW (round 5): a servant lover is fate's find, minted
    # unwed and without the trait, so a lord married on START_DATE takes
    # none — the pair would be adultery that only one of them holds.
    if _wed_to_another(forge_marriage_spans(realm), player.id, None):
        print(f"[bonds] {genuine} of {wants} lover(s) found; no servant roll "
              f"(the lord is married: the adultery law)")
        return []
    roll = random.Random(f"servantlover:{player.id}").random()
    if roll >= SERVANT_LOVER_CHANCE:
        print(f"[bonds] {genuine} of {wants} lover(s) found; the servant roll: "
              f"{roll:.2f} >= {SERVANT_LOVER_CHANCE} -> none")
        return []
    print(f"[bonds] {genuine} of {wants} lover(s) found; the servant roll: "
          f"{roll:.2f} < {SERVANT_LOVER_CHANCE} -> "
          f"{'a servant lover' if missing == 1 else f'{missing} servant lovers'}")
    if getattr(realm, "player_bonds", None) is None:
        realm.player_bonds = []
    out, taken = [], set()
    for n in range(missing):
        made = mint_servant_lover(realm, player, n, taken)
        if made is None:
            print("[bonds] no household post fits a servant lover — none made")
            break
        soul, key, looks, title = made
        taken.add(key)
        realm.add(soul, role=title, relative_to=player)
        try:
            settle(soul, f"servantlover:web:{player.id}:{n}")
            realm.gen_met.add(frozenset((player.id, soul.id)))
            soul.attractions[player.id] = max(soul.attractions.get(player.id, 0), 80)
            soul.opinions[player.id] = max(soul.opinions.get(player.id, 0),
                                           LOVER_MIN_OPINION)
            for row in (relationships_map or {}).get(soul.id, []) or []:
                if row["char"].id == player.id:
                    row["attraction"] = soul.attractions[player.id]
                    row["opinion"] = soul.opinions[player.id]
            realm.player_bonds.append((soul.id, "lover", soul.name))
            _set_player_bond_flag(relationships_map, soul.id, player.id, "lover")
        except Exception:
            if unsettle is not None:
                unsettle(soul)
            realm.player_bonds = [b for b in realm.player_bonds if b[0] != soul.id]
            raise
        if not _player_lover_matches(realm, soul):
            print(f"[bonds] WARNING: the servant lover {soul.name} no longer "
                  f"fits the lord's tastes after settling")
        print(f"[bonds] the servant lover: {soul.name}, {title}, {soul.age}, "
              f"{looks}")
        out.append(soul)
    return out


def assign_court_bonds(realm, player, chars):
    """A soul of the lord's court knows somebody in the OTHER one.

    Until now nobody in the player's household had ever met a soul of another
    court except by marriage — every cross-court tie in the world was the
    lord's own. Each soul the intro writes (his blood, his consort, his
    council) may take ONE friend or rival abroad, six in the realm.

    THE FOREIGN HALF STAYS THIN. It is not added to `gen_met_extra` and its
    tier is not forced: an in-law's shape, a connection rather than a sheet.
    Returns `realm.court_bonds = [(a_id, b_id, kind)]`; `insert_into_db`
    writes those edges itself, because the organic NPC-NPC pass wants ±80
    mutual and these stand at |60|.
    """
    realm.court_bonds = []
    if player is None:
        return realm.court_bonds
    roots = _root_anchor_map(realm, player.id)
    living = {c.id: c for c in chars}

    foreign = [c for c in chars
               if c.id != player.id
               and roots.get(c.id) != player.id
               and not is_infant(getattr(c, "age", None))]
    if not foreign:
        # A KING START maps every soul in the realm to the player: there is
        # no other court to reach into, and that is not a failure.
        print("      * no other court in the realm: the lord's people keep to their own")
        return realm.court_bonds

    court = []
    for entry in realm.characters:
        ch = entry["char"]
        if ch.id == player.id or ch.id not in living:
            continue
        if getattr(ch, "gen_dead", False) or is_infant(getattr(ch, "age", None)):
            continue
        if enrich_tier.tier_for_entry(entry, player.id) != enrich_tier.TIER_EAGER:
            continue
        court.append(ch)
    court.sort(key=lambda c: c.id)

    taken = set()
    for ch in court:
        if len(realm.court_bonds) >= COURT_BOND_BUDGET:
            break
        cands = []
        for other in foreign:
            if other.id in taken or other.id == ch.id:
                continue
            if frozenset((ch.id, other.id)) in realm.gen_met:
                continue
            a = getattr(ch, "opinions", {}).get(other.id, 0)
            b = getattr(other, "opinions", {}).get(ch.id, 0)
            if a >= COURT_BOND_FLOOR and b >= COURT_BOND_FLOOR:
                cands.append((min(a, b), other, "friend"))
            elif a <= -COURT_BOND_FLOOR and b <= -COURT_BOND_FLOOR:
                cands.append((min(-a, -b), other, "rival"))
        if not cands:
            continue
        cands.sort(key=lambda t: (-t[0], t[1].id))
        rng = random.Random(f"courtbond:{ch.id}")
        _score, other, kind = cands[0] if len(cands) == 1 else rng.choice(cands[:3])
        taken.add(other.id)
        realm.gen_met.add(frozenset((ch.id, other.id)))
        realm.court_bonds.append((ch.id, other.id, kind))
        print(f"      * {kind} across courts: {ch.name} <-> {other.name}")

    if not realm.court_bonds:
        print("      * no soul of the court found a match in the other one")
    return realm.court_bonds


def bond_word(is_crush, is_rival, is_friend):
    """The stance one soul holds toward another, as a phrase the enrichment
    prompt can build a memory's hinge from. None when nothing burns."""
    if is_crush and is_rival:
        return "a poisoned longing — drawn to them, yet you despise them"
    if is_crush:
        return "smitten — they stir something romantic in you"
    if is_rival:
        return "a rivalry — you hold them in open contempt"
    if is_friend:
        return "a fast friendship — you trust them like few others"
    return None


def _secret_deed_field(char):
    """{"secret_deed": {...}} for a soul past_dealer chose a deed for, else {}
    (db/past_dealer.profile_field holds the shape)."""
    sd = getattr(char, "secret_deed", None)
    if not isinstance(sd, dict):
        return {}
    try:
        from db import past_dealer as _past_p
        f = _past_p.profile_field(sd, char.id)
    except Exception as exc:
        print(f"      * secret_deed for {getattr(char, 'name', '?')} skipped: {exc}")
        return {}
    return {"secret_deed": f} if f else {}


def _build_profile(entry, relationships_map):
    """One character's enrichment profile (shared by batch + individual
    fallback — this was duplicated inline before the concurrency hoist).
    Uses random.Random(char.id): deterministic per character, thread-safe."""
    char = entry["char"]
    role = entry["role"] or entry["relation"] or "Courtier"
    # "Secret Child" is not dealt to the model (the wizard book, E9): its words
    # are a dedicated call of their own (db/lover_child.py), after this pass.
    _hidden = [t for t in (char.hidden_traits or []) if t != _SECRET_CHILD]

    tier1_list = []
    tier2_list = []
    for r in relationships_map.get(char.id, []):
        if "Shadow" in r["char"].roles:
            continue
        is_tier1 = (r["relation"] is not None) or r["is_friend"] or r["is_rival"] or r["is_crush"]
        # WHO THE ASSOCIATE IS, not just what they are called. This entry used
        # to carry a name, a relation (defaulting to the bare word
        # "Acquaintance") and nothing else — so the model was ordered to write
        # two specific memories about a person whose trade, rank and age it had
        # never been told. There is nothing to build a particular scene out of
        # but the name, and the model did the only thing left: it wrote a look
        # exchanged in a pretty place. 62% of edge memories carried no date and
        # roughly half were built on a glance. A prompt cannot demand a
        # specificity the payload does not carry, so the payload carries it now
        # — the other soul's station, age and visible nature, which is exactly
        # what two people's business with each other is made of.
        _o = r["char"]
        is_fem_o = bool(_o.gender and str(_o.gender).upper().startswith("F"))
        info = {
            "id": _o.id,
            "name": _o.name,
            "gender": _o.gender or ("Female" if is_fem_o else "Male"),
            "pronoun": "she" if is_fem_o else "he",
            "pronoun_object": "her" if is_fem_o else "him",
            "pronoun_possessive": "her" if is_fem_o else "his",
            "relation": r["relation"] or "Acquaintance",
            # 'role', NOT 'station': the profile's own 'station' is a BAND
            # (noble/officer/commoner) that DRESS_BY_STATION keys off, and
            # reusing the word here for a role name would hand the model one
            # key with two meanings in a prompt where it decides what a soul
            # wears. roles[0] is the container role ('Resident'), never this.
            "role": station_role(getattr(_o, "roles", None), fallback="commoner"),
            "age": _o.age,
        }
        # VISIBLE traits only — what this soul could actually have seen of them.
        # Their hidden traits are theirs, and leaking them here would hand every
        # associate a secret they were never told.
        _vt = list(getattr(_o, "visible_traits", None) or [])[:2]
        if _vt:
            info["their_nature"] = ", ".join(_vt)
        # NO MEMORY MATERIAL RIDES HERE ANY MORE. The dealt subject, place,
        # object, outcome, verdict and date used to be handed to the
        # enrichment call — but db/memory_gen.py owns both sides of memory
        # now and deals its own. Anything left here was dealt twice, and a
        # noun the model was shown but never asked to use is a noun it pastes
        # into the bio instead. The associate themselves STAYS: a secret may
        # legally name them, and the bio may know who they live beside.
        bond = bond_word(r["is_crush"], r["is_rival"], r["is_friend"])
        if bond:
            info["bond"] = bond
        (tier1_list if is_tier1 else tier2_list).append(info)

    _IMMEDIATE_KIN = ("Mother", "Father", "Spouse", "Sibling", "Child")
    living_kin = []
    living_parents = set()
    for r in relationships_map.get(char.id, []):
        _o = r["char"]
        if "Shadow" in getattr(_o, "roles", ()) or getattr(_o, "is_dead", False):
            continue
        _rel = r.get("relation")
        if _rel in _IMMEDIATE_KIN:
            living_kin.append(f"{_rel}: {_o.name}")
            if _rel in ("Mother", "Father"):
                living_parents.add(_rel.lower())
    char._living_parents = living_parents

    rnd = random.Random(char.id)
    rnd.shuffle(tier1_list)
    selected_t1 = tier1_list[:2]
    rnd.shuffle(tier2_list)
    selected_t2 = tier2_list[:2]

    # Intro cast (the player's kin & council): GUARANTEE the lord is a close
    # associate — so the model writes concrete edge-memories of the lord — and
    # flag a `lord` block asking for the lord's own memory of this soul too.
    lord_rel = getattr(char, "_lord_relation", None)
    lord_block = None
    if lord_rel and _LORD_ID:
        is_fem_lord = bool(_LORD_GENDER and str(_LORD_GENDER).upper().startswith("F"))
        lord_pronoun = "she" if is_fem_lord else "he"
        lord_p_obj = "her" if is_fem_lord else "him"
        lord_p_pos = "her" if is_fem_lord else "his"
        others = [i for i in (selected_t1 + tier1_list + tier2_list) if i["id"] != _LORD_ID]
        lord_entry = next((i for i in (tier1_list + tier2_list) if i["id"] == _LORD_ID), None)
        if not lord_entry:
            lord_entry = {
                "id": _LORD_ID, "name": _LORD_NAME,
                "gender": _LORD_GENDER or ("Female" if is_fem_lord else "Male"),
                "pronoun": lord_pronoun,
                "pronoun_object": lord_p_obj,
                "pronoun_possessive": lord_p_pos,
                "relation": lord_rel,
                "role": _LORD_STATION or "lord", "age": _LORD_AGE,
            }
        selected_t1 = [lord_entry] + others[:1]
        lord_block = {
            "id": _LORD_ID, "name": _LORD_NAME,
            "gender": _LORD_GENDER or ("Female" if is_fem_lord else "Male"),
            "pronoun": lord_pronoun,
            "pronoun_object": lord_p_obj,
            "pronoun_possessive": lord_p_pos,
            "relation": lord_rel,
            "role": _LORD_STATION or "lord", "age": _LORD_AGE,
        }
        # The soul's stance toward the lord rides along, so both the edge
        # memory and the lord_memory can hinge on the bond as it stands.
        lord_r = next((r for r in relationships_map.get(char.id, [])
                       if r["char"].id == _LORD_ID), None)
        if lord_r:
            bond = bond_word(lord_r["is_crush"], lord_r["is_rival"], lord_r["is_friend"])
            if bond:
                lord_block["bond"] = bond
                lord_entry.setdefault("bond", bond)

    profile = {
        "id": char.id,
        "name": char.name,
        "gender": char.gender,
        "age": char.age,
        "role": role,
        "roles": list(getattr(char, "roles", None) or []),
        # Station is CANON for the clothing field (gen_style.DRESS_BY_STATION).
        # Without it the model never learned a soul was noble — `role` is blank
        # for kin — and dressed lords' daughters as scullions.
        "station": outfit_store.station_of(
            char.is_noble, getattr(char, "roles", None),
            getattr(char, "title_tier", None)),
        "sexuality": char.sexuality,
        "visible_traits": char.visible_traits,
        "physical_traits": char.physical_traits,
        # The soul's admired poles (db/soul.py dice). Without them the bio and
        # goals could contradict the very sheet the parley engine later runs on.
        "values": list(getattr(char, "values", None) or []),
        # What they are good and poor at (rule 8c), so the goals and the
        # personality follow the skills (bug inbox 10-29).
        "skills": _skills_mod.sheet_bands(
            char.id, list(char.visible_traits or []) + list(char.hidden_traits or [])
            + list(char.physical_traits or []),
            getattr(char, "roles", None), bool(char.is_noble)),
        # The rolled body is canon — the prompt rules require the generated
        # physical_description to match it (height, build, hair, eyes, face).
        "physique": _physique_line(char),
        # A vampire's body stopped at its turned age (vampires V1); the
        # physique line already reads at that age, and this says why.
        **_looks_age_field(char),
        "hidden_traits": _hidden,
        # WHO IT WAS WITH, decided by the dice and not by the model. Present
        # only on a soul holding a two-way scandal; the secret rule in the
        # prompt keys off it.
        **({"secret_partner": char.secret_partner}
           if getattr(char, "secret_partner", None) else {}),
        # THE DEED THE SECRET TELLS (db/past_dealer, drama arcs Stage S):
        # chosen in code from the soul's own dealt past. Absent when none.
        **_secret_deed_field(char),
        "relationships": {
            "close_associates": selected_t1,
            "acquaintances": selected_t2
        },
        **({"living_kin": living_kin} if living_kin else {}),
        # (No place/turns_on/outcome_kind/verdict_stance/when — memory_gen
        # deals its own now. See the note in the associate block above.)
    }
    for trait, prefix in (("Hideous", "an ugly face — "), ("Homely", "a plain face — ")):
        if trait in (char.physical_traits or []):
            from db import portrait as _portrait
            flaws = _portrait._ugly_features(char.id, trait)
            profile["face_flaws"] = prefix + ", ".join(flaws)
            break
    # Faith. The richest fact we were withholding: it shapes oaths, feasts,
    # what a secret can even BE, and what the clergy wear. The SECRET faith is
    # a hidden fact (heretics, and the Cynical who believe in nothing) and rides
    # with hidden_traits — the secret-writing rule can then grow the secret out
    # of it, which beats any dice roll for a crypto-pagan in a Christian hall.
    faith = religion_catalog.get(getattr(char, "religion_id", None) or "")
    if faith:
        profile["faith"] = faith.get("name")
    # Only a DEALT secret faith. religion_catalog.get("") resolves to the
    # catalog's fallback (Catholicism), so looking up an empty id handed EVERY
    # soul a secret Catholic faith: the two branches below never fired, and a
    # two-year-old in a Slavic pagan house hid a wooden cross (09-29 playtest).
    _sec_rel = getattr(char, "secret_religion_id", None)
    secret_faith = religion_catalog.get(_sec_rel) if _sec_rel else None
    if secret_faith:
        profile["secret_faith"] = secret_faith.get("name")
    elif (char.age or 0) >= 13 and not _FAITH_TRAITS.intersection(
            char.hidden_traits or []):
        # THE BAN, AS A PER-PROFILE FIELD. This module already learned the
        # lesson once, three lines below: "the model obeys per-profile FIELDS
        # where it shrugs off batch-wide prohibitions". The prohibition on
        # faith-secrets was living in the batch prompt, and the souls who
        # leaked past it were precisely the ones with NO steering field of
        # their own — the `elif` handed a secret_domain only to souls with no
        # hidden traits, so Narcissist, Against Nature and Sterile souls (and the
        # player's own twin) went to the model with the trait and nothing
        # else, and the model spent that freedom on its favourite trope.
        # Every soul the dice dealt no secret faith now carries the refusal
        # in their own profile, where it is obeyed.
        # Stated flat and once. An earlier draft of this field spelled out
        # everything the secret must NOT be about, which is the same mistake
        # rule 5 used to make in longer form: naming the trope is most of
        # what summons it. Say what is true and stop.
        profile["faith_is_settled"] = (
            f"Public and ordinary. This soul's secret lies elsewhere in "
            f"their life.")
    if not secret_faith and not _hidden and (char.age or 0) >= 13:
        # A dealt DOMAIN for the small private secret. The model obeys
        # per-profile FIELDS where it shrugs off batch-wide prohibitions
        # (secret_faith proves it): without this, a pagan world's cast came
        # out 17/24 secretly praying to Christ — none of them dealt.
        profile["secret_domain"] = _secret_domain_of(char.id)
    if getattr(char, "title_tier", None):
        profile["title"] = char.title_tier
    # NO `lord` BLOCK IN THE PAYLOAD. It existed so the model could write the
    # LORD'S OWN memory of this soul, and that field is gone with the clean
    # cut — no prompt in the codebase asks for lord_memory any more. Left in,
    # it was pure prompt bloat on a call already using 78% of its slot.
    # `lord_block` still earns its keep above, where it puts the lord FIRST
    # in close_associates.
    # The wizard's whispered backstory: the model grows the secret, goals
    # and memories from the player's own seed instead of pure dice.
    hint = getattr(char, "backstory_hint", "")
    if hint:
        profile["backstory"] = hint
    # Twinhood is a defining fact — the prompt tells the model to write it
    # into the bio and memories (names resolved by _mark_twin_notes).
    twins = getattr(char, "twin_names", None)
    if twins:
        profile["twin_of"] = twins
    return profile


def _mark_twin_notes(realm):
    """Resolve twin_ids (stamped by generate_family when a shared-birth roll
    lands) into partner NAMES once the cast is named, so each twin's
    enrichment profile carries the fact and their bio can state it."""
    by_id = {e["char"].id: e["char"] for e in realm.characters}
    for e in realm.characters:
        ch = e["char"]
        ids = getattr(ch, "twin_ids", None)
        if ids:
            ch.twin_names = [by_id[i].name for i in ids if i in by_id]


def _council_titles():
    """Every title that seats a soul at a council table — the fixed offices
    plus each faith's court-clergy style (Court Imam, Court Volkhv…). The
    fixed set alone skipped every non-Christian chaplain from the intro
    cast, so their lord_memory never got written."""
    base = {"Chancellor", "Marshal", "Steward", "Spymaster", "Seneschal", "Advisor",
            "Chaplain", "Court Chaplain", "Physician", "Court Physician"}
    try:
        from db.religion_catalog import CATALOG
        base |= {e["clergy"]["court"] for e in CATALOG.values()
                 if e.get("clergy", {}).get("court")}
    except Exception:
        pass
    return base


def _mark_lord_intro(realm, player):
    """Flag the player's intro cast (kin + council) before enrichment, so each
    one's profile carries a `lord` block and their enrichment writes the shared
    memory. Also stashes the lord id/name the profile builder reads."""
    global _LORD_ID, _LORD_NAME, _LORD_STATION, _LORD_AGE, _LORD_GENDER, _LORD_DOB
    _LORD_ID = player.id
    _LORD_NAME = player.name
    _LORD_STATION = station_role(getattr(player, "roles", None), fallback="lord")
    _LORD_AGE = getattr(player, "age", None)
    _LORD_GENDER = getattr(player, "gender", "Male")
    _LORD_DOB = getattr(player, "dob", None)
    council = _council_titles()
    for e in realm.characters:
        ch = e["char"]
        if ch.id == player.id:
            continue
        if getattr(ch, "gen_dead", False):
            continue  # no shared living memory with a parent gone before the start
        rel = None
        if e.get("relative_to") is player and e.get("relation"):
            rel = e["relation"]
        elif getattr(ch, "council_of", None) == player.id:
            # Only the PLAYER's own officers — the liege keeps his own court
            # now, and his chancellor holds no shared memory with the lord.
            rel = (e.get("role") if e.get("role") in council else
                   next((r for r in (getattr(ch, "roles", []) or []) if r in council), None))
        if rel:
            ch._lord_relation = rel


# The lord's recollection of his intro cast is no longer swept up here: it is
# written, like every other memory, by the dedicated per-soul call in
# db/memory_gen.py. _mark_lord_intro above still tags the cast, which is what
# that call reads.


# --- Secrets: the dice deal faith-secrets, never the model ---------------------
# The domain a small private secret grows from, dealt per soul (stable across
# regeneration). The examples ride into the prompt — this model under-delivers
# on abstract nouns and obeys concrete ones.
_SECRET_DOMAINS = {
    # A QUIET SECRET HOLDS NO DEED (drama arcs, 2026-10-20). The forge deals
    # every affair, theft and killing as a real deed (db/past_dealer.py) and a
    # trait-backed secret tells one of those. These domains are for the souls
    # with none: a private matter, never a bedding and never a crime. Measured
    # on the first drama-arcs forge: with "a kiss regretted", "a forged tally"
    # and "a poached deer" here, souls with no Adulterer or Thief trait
    # confessed years of adultery and a poaching the record never held.
    "love": "love or longing -- a feeling never spoken and never acted on, a letter written and kept back",
    "coin": "coin -- a debt still owed, a sum kept back from the household's reckoning",
    "kin": "kin -- a deathbed promise left unkept, a sibling's letter left unanswered, a quarrel never mended",
    "pride": "pride -- they cannot read the letters they pretend to, a boast that was a lie, a skill claimed and never learned",
    "shame": "an old shame -- a scar got shamefully and not as they tell it, a fear of deep water or of dogs, a night of cowardice no one saw",
    "wrong": "a small unkindness -- a lie told once to spare themselves, a kindness refused, a word they never took back",
    "body": "the body -- failing eyesight kept from the household, a trembling hand hidden in a sleeve, a weakness of the chest",
}


def _secret_domain_key_of(cid):
    """WHICH domain the dice dealt this soul -- the bare key ("coin").

    Split out from _secret_domain_of because the two callers want different
    halves of the same draw: the PROMPT wants the descriptive line (the
    examples are what make this model obey), while the stored `kind` wants a
    token that can be COMPARED. `secret_store.truth_of` tests a rumour by
    matching `kind`, and a kind holding a whole sentence of examples is a kind
    no claim can ever name -- every domain secret would be untestable.

    Same seed, same sorted list, same single draw as before, so the domain a
    given soul is dealt does not move.
    """
    rng = random.Random(f"secretdom:{cid}")
    return rng.choice(sorted(_SECRET_DOMAINS))


def _secret_domain_of(cid):
    """The descriptive line for that domain -- what rides into the prompt."""
    return _SECRET_DOMAINS[_secret_domain_key_of(cid)]


# --- What the lord's memory of a soul is ABOUT ---------------------------------
# The backfill prompt is byte-identical for every soul and the batch rule is one
# line for the whole cast; the only thing that varied was a name, a relation
# noun, three traits and an age. Handed that little, a small model collapses onto
# whatever opening it likes best, and a whole intro cast came out in one voice:
# in the played world nine of thirteen recollections were a character SUMMARY
# rather than a remembered event, three of them opening on the identical
# "<Name> has a way of ..." and the rest on "<Name> is <metaphor>".
#
# So the dice choose what the memory is ABOUT, per pair, before the model is
# asked — the same trick _SECRET_DOMAINS plays, and for the same reason: this
# model shrugs off a batch-wide instruction and obeys a field sitting in its own
# profile. Concrete nouns, no quotable sentences (the LLM parrots any line it is
# shown — see no-example-lines-in-prompts).
_MEMORY_KINDS = {
    "secret": "a moment that brushed against what this soul keeps hidden — the "
              "lord saw or half-saw something not meant for him, and let it lie",
    "trait": "the day their nature showed plainly in an act — not described, DONE",
    "refusal": "something they refused, or held to when it cost them",
    "craft": "them at their work or their station, doing the thing they are for, "
             "and doing it well or badly",
    "body": "their body or their bearing — an illness, a wound, a way of standing "
            "or moving the lord has never forgotten",
    "third": "a scene with a THIRD person present, where what passed between "
             "those two told the lord something about this soul",
    "feast": "a feast, a holy day or a burial — the year's turning, and what "
             "this soul did with it",
    "place": "somewhere in the demesne: a road, a river, a room, a field, and "
             "what happened there",
    "quarrel": "a disagreement with the lord himself, settled or still open",
    "kindness": "an unlooked-for kindness in either direction, never repaid or "
                "never spoken of",
}


def _memory_kind_of(lord_id, other_id):
    """Stable per PAIR — the same lord and soul always draw the same kind, so a
    regenerated world tells the same story."""
    rng = random.Random(f"lordmem:{lord_id}|{other_id}")
    return _MEMORY_KINDS[rng.choice(sorted(_MEMORY_KINDS))]


def _season_from_month(m):
    return ("winter" if m in (12, 1, 2)
            else "spring" if m in (3, 4, 5)
            else "summer" if m in (6, 7, 8)
            else "autumn")


def _calc_age_on(dob, d):
    return d.year - dob.year - ((d.month, d.day) < (dob.month, dob.day))


def memory_when_of(a_id, a_dob, b_id, b_dob, salt="", min_age_a=None,
                   min_age_b=None):
    """A date both parties lived through, seeded per ORDERED pair.
    Returns (datetime.date, payload_dict) or (None, None) when the younger
    party was under 5 at the start date -- a soul that young has no
    long-term memory, and callers must simply write fewer memories rather
    than inventing one.

    `min_age_a` / `min_age_b` raise the floor for that party: a lord's
    dealings with his steward need BOTH old enough to deal, so the window
    opens at the latest of the younger party's fifth birthday and each
    party's own minimum. Absent, nothing changes for any existing caller."""
    if not a_dob or not b_dob:
        return None, None
    if isinstance(a_dob, str):
        try:
            a_dob = datetime.date.fromisoformat(a_dob)
        except Exception:
            return None, None
    elif isinstance(a_dob, datetime.datetime):
        a_dob = a_dob.date()
    if isinstance(b_dob, str):
        try:
            b_dob = datetime.date.fromisoformat(b_dob)
        except Exception:
            return None, None
    elif isinstance(b_dob, datetime.datetime):
        b_dob = b_dob.date()
    younger_dob = max(a_dob, b_dob)
    try:
        floor = younger_dob.replace(year=younger_dob.year + 5)
    except ValueError:
        floor = younger_dob.replace(year=younger_dob.year + 5, day=28)
    for dob, min_age in ((a_dob, min_age_a), (b_dob, min_age_b)):
        if not min_age:
            continue
        try:
            a_floor = dob.replace(year=dob.year + int(min_age))
        except ValueError:
            a_floor = dob.replace(year=dob.year + int(min_age), day=28)
        floor = max(floor, a_floor)
    if floor >= START_DATE:
        return None, None
    span = (START_DATE - floor).days
    rng = random.Random(f"memwhen:{a_id}|{b_id}{salt}")
    d = floor + datetime.timedelta(days=rng.randrange(span))
    payload = {
        "years_ago": START_DATE.year - d.year,
        "season": _season_from_month(d.month),
        "you_were": _calc_age_on(a_dob, d),
        "they_were": _calc_age_on(b_dob, d),
    }
    return d, payload


def memory_when_solo(dob, salt=""):
    """A single-party date a soul lived through, seeded per soul.
    Returns (datetime.date, payload_dict) or (None, None) when the soul
    was under 5 at the start date.
    """
    if not isinstance(dob, (datetime.date, datetime.datetime)) and isinstance(salt, (datetime.date, datetime.datetime)):
        dob, salt = salt, str(dob)
    if not dob:
        return None, None
    if isinstance(dob, str):
        try:
            dob = datetime.date.fromisoformat(dob)
        except Exception:
            return None, None
    elif isinstance(dob, datetime.datetime):
        dob = dob.date()
    try:
        floor = dob.replace(year=dob.year + 5)
    except ValueError:
        floor = dob.replace(year=dob.year + 5, day=28)
    if floor >= START_DATE:
        return None, None
    span = (START_DATE - floor).days
    rng = random.Random(f"memwhen:{salt}")
    d = floor + datetime.timedelta(days=rng.randrange(span))
    payload = {
        "years_ago": START_DATE.year - d.year,
        "season": _season_from_month(d.month),
        "you_were": _calc_age_on(dob, d),
    }
    return d, payload


# What passed between two souls is dealt per pair, exactly as the lord's
# memory_kind is above — the table and the roll live in gen_style beside the
# rule that spends them (imported at the top as _edge_dealings_of).


# What a faith-flavoured secret smells like. Word-bounded so 'faithful' and
# names like Godwin pass; generous otherwise — a false positive only costs a
# soul its LLM secret, a false negative ships the trope the dice never dealt.
#
# 'christian' IS listed separately from 'christ', and must stay that way: the
# word boundary that keeps Godwin safe also meant \bchrist\b never matched
# "Christian", so the single most literal spelling of the trope — "he is
# secretly a Christian" — walked straight through the guard for as long as it
# has existed. Same trap for every -ian/-ish form below.
_FAITH_SECRET_WORDS = [
    "christ", "christian", "christians", "christendom", "catholic", "catholics",
    "orthodox", "jew", "jews", "jewish", "muslim", "muslims", "moslem",
    "saracen", "saracens", "allah", "hashem", "yahweh", "torah", "talmud",
    "quran", "gospel", "gospels", "scripture", "scriptures", "psalter", "psalm",
    "psalms", "testament", "creed", "church", "chapel", "abbey", "minster",
    "synagogue", "mosque", "cloister", "mass", "liturgy", "vespers",
    "matins", "sermon", "communion",
    "priest", "priests", "priestess", "monk", "monks", "nun", "nuns", "abbot",
    "bishop", "imam", "rabbi", "chaplain", "clergy", "crucifix", "rosary",
    "icon", "icons", "hymn", "hymns", "baptism", "baptised", "baptized",
    "christened", "sabbath", "pilgrim", "pilgrimage", "crusade",
    "pray", "prays", "prayer", "prayers", "prayed", "praying", "salvation",
    "damnation", "damned", "heaven", "hell", "god", "gods", "goddess", "deity",
    "divine", "holy", "unholy", "sacred", "faith", "faiths", "heathen",
    "heathens", "pagan", "pagans", "heresy", "heretic", "heretical", "apostate",
    "apostasy", "unbeliever", "infidel", "convert", "converted", "conversion",
    "rite", "rites", "ritual", "rituals", "altar", "shrine", "relic", "relics",
    "saint", "saints", "angel", "demon", "devil", "blasphemy", "sacrifice",
    "idol", "idols", "worship", "worships", "worshipped", "devotion",
    "devotions", "devout", "piety", "pious", "soul's judgment",
]


# Derived words that are ordinary English first and a religion second. Every
# one of these was actually produced by the harvest below: "Sisters of the Moon"
# yielded 'sisters', which appears in half the secrets ever written about kin.
_DERIVED_STOPWORDS = {"sisters", "sister", "moon", "lunar", "unbelieving",
                      "perfect", "elder", "scholar", "philosopher", "great"}


def _catalog_faith_words():
    """Every faith's own label, adjective and named gods, straight from the
    catalog — so adding a religion extends this guard without touching it.

    A NAME contributes only its faith-label tokens (Catholicism, Orthodoxy,
    Islam, Tengrism...), never every long word in it: "Sisters of the Moon"
    must not put 'sisters' into a pattern that decides whether a secret is
    about religion.

    Clergy TITLES are left out entirely for the same reason — 'Perfect',
    'Elder', 'Sister', 'Scholar' and 'Philosopher' are ordinary English before
    they are offices, and a guard that fires on "a perfect summer" is worse
    than no guard.
    """
    words = set()
    try:
        from db import religion_catalog as _rc
        for e in _rc.CATALOG.values():
            for token in (e.get("name") or "").split():
                t = token.lower()
                if t.endswith(("ism", "ity", "oxy")) or t == "islam":
                    words.add(t)
            adj = (e.get("adjective") or "").strip().lower()
            if len(adj) > 3:
                words.add(adj)
            for ded in e.get("dedications") or []:
                ded = ded.strip().lower()
                # 'St. Peter' rides as a PHRASE; a bare 'Peter' is somebody's
                # name long before it is a saint's.
                if ded and (ded.startswith("st.") or " " not in ded):
                    words.add(ded)
    except Exception as exc:
        print(f"[secrets] catalog faith words unavailable: {exc}")
    return words - _DERIVED_STOPWORDS


_FAITH_SECRET_RX = re.compile(
    r"(?i)\b(" + "|".join(re.escape(w) for w in sorted(
        set(_FAITH_SECRET_WORDS) | _catalog_faith_words(), key=len, reverse=True))
    + r")\b")

# The stand-ins when the model writes religion anyway: grounded, first-person,
# seeded per soul so a re-run keeps the same secret.
#
# These used to be fourteen fixed lines, and they were MOODS, not secrets — "I
# have loved someone I may not have for years, and never once said so" names
# nobody, dates nothing, and could never be found out. It read as poetry where
# the prompt (gen_style.SECRET_PARTICULARS) demands a fact. Worse, every soul the
# guard caught drew from the same fourteen, so a big world repeated them.
#
# They are TEMPLATES now, filled per soul from its own seeded RNG: a year, a
# duration, an amount, a role, a reason. What they must never do is invent KIN,
# lords or places — the graph holds the real ones and a fabricated brother is a
# contradiction the dossier will expose. Village ROLES (the reeve, a carter) are
# safe anywhere and are what carry the specificity instead.
#
# Nothing here may trip _FAITH_SECRET_RX: the guard would then object to its own
# output. secret_guard_probe.py checks that over a wide sample.
_FALLBACK_TRADES = ["reeve", "miller", "smith", "carter", "thatcher", "cooper",
                    "shepherd", "weaver", "tanner", "fletcher"]
_FALLBACK_SEASONS = ["spring", "summer", "autumn", "winter"]

# Numbers spell OUT. "9 years back" reads like a ledger; "nine years back" reads
# like a man talking, and it matches the house style SECRET_PARTICULARS teaches
# the model ("eleven shillings", "three winters ago").
_NUM_WORDS = [
    "", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen", "twenty", "twenty-one", "twenty-two",
    "twenty-three", "twenty-four",
]

# (template, minimum age this could plausibly have happened to)
# {when} is a whole phrase ("a year ago" / "nine years ago") so 1 never reads as
# "1 years". {trade} is BARE ("miller") — templates supply their own article, or
# "the same {trade}" comes out as "the same the miller".
# WHICH STAND-IN SUITS WHICH DEED. _guard_secret replaces a faith-flavoured
# secret with one of the templates below, and until 2026-09-03 it chose at
# random — so a soul the dice dealt `Thief` could have their secret swapped for
# one about failing eyesight. That was survivable while the secret stood alone.
# It is not now: the merged whole-soul call writes the secret AND the memories
# in one breath, so the memories still describe the ORIGINAL deed and the
# player reads a thief who remembers stealing and confesses to a bad tooth.
# Observed live on Beorn Smith, 2026-09-03.
#
# A trait with no entry here keeps the old free choice, which is right: there
# is no stand-in that reads like a Witch's rites, and inventing one would be
# the faith-trope leak the guard exists to stop.
_FALLBACK_DOMAIN_FOR_TRAIT = {
    "Thief": ("wrong", "coin"),
    "Embezzler": ("coin",),
    "Adulterer": ("love",),
    "Incestuous": ("love",),
    "Against Nature": ("love",),
    "Deviant": ("love",),
    "Traitor": ("kin", "shame"),
    "Spy": ("kin", "coin"),
    "Schemer": ("kin", "pride"),
    "Sadistic": ("shame",),
    "Murderer": ("shame",),
    "Kinslayer": ("kin", "shame"),
    # Their OWN stand-ins (user, 2026-10-20: "the secret is sterile, but the
    # description is about a tooth"): the body lines are about other failings.
    "Sterile": ("sterile",),
    "Narcissist": ("pride",),
}

_FALLBACK_TEMPLATES = [
    # love / longing
    ("I lay with {lover} through one {season} {when} and for {dur} after, until "
     "{lover_end}. My household believes I was carting to market those "
     "evenings.", 18, "love"),
    ("I have wanted {lover} since the {season} of {when} and have never said one "
     "word of it, because saying it would cost me the only work I have.", _ROMANCE_MIN, "love"),
    # coin
    ("I owe {sh} shillings to a horse-trader two valleys over, borrowed {when} "
     "when the roof went, and I have paid him nothing since the first year.", 20, "coin"),
    ("I have {sh} shillings buried under the third post of my own doorway. I put "
     "the first of it there {when} and have never told a living soul, not even "
     "at my worst.", 18, "coin"),
    ("For {dur} I shorted the {trade} a penny in every reckoning and pocketed "
     "it. It came to near {sh} shillings before I lost my nerve and stopped, "
     "{when}.", 18, "coin"),
    # kin / promise
    ("I swore at a deathbed, one {season} {when}, that I would take in the "
     "children. I did not. They went to the {trade} instead and I have not asked "
     "after them since.", 22, "kin"),
    ("A letter came for me {when} that I burned unread, because I knew the hand "
     "and knew what it would ask of me. I have let everyone believe it never "
     "came.", 16, "kin"),
    # pride
    ("I cannot read. I have nodded over written things for {dur} and had the "
     "{trade} tell me quietly what they said, and I pay him in ale for it.", 14, "pride"),
    ("I have claimed since I was young that I served years at arms. I served one "
     "{season}, {when}, took a knock on the head in the first week, and was sent "
     "home.", 20, "pride"),
    # shame / cowardice
    ("The {season} the fever came through, {when}, I ran and left the {trade} to "
     "it. He lived, and he has never once said so in front of anyone, which is "
     "worse.", 16, "shame"),
    ("I broke the good crock {when} and let a child take the beating for it. I "
     "have thought of it most weeks since and never once owned it.", 13, "shame"),
    # small wrongs
    ("I have taken {head} of the lord's deer out of the wood over the last {dur} "
     "— the last of them this {season} — and sold every one of them to the same "
     "{trade}, who asks no questions.", 16, "wrong"),
    ("I borrowed a good axe from the {trade} one {season} {when}, told him it "
     "was stolen off me, and I have been using it ever since.", 15, "wrong"),
    ("I moved the boundary stone at the top of my strip a full pace {when}, on a "
     "night with no moon, and have had the better of my neighbour by that much "
     "every harvest since.", 18, "wrong"),
    # the body
    ("My sight has been going for {dur} — it began one {season} {when}, and I "
     "have learned the paths by counting paces so no one sees me hesitate. I "
     "dread the day I am asked to read a tally aloud.", 14, "body"),
    ("I have had a tooth rotting at the back of my jaw since {when}, and for the "
     "last {dur} it has woken me most nights. I chew on the other side and say "
     "nothing, because I have watched what the barber does about teeth.", 13, "body"),
    ("I have not been able to lift with my right arm since I wrenched it one "
     "{season} {when}. I have hidden it for {dur} by finding reasons the work is "
     "better done by someone else.", 16, "body"),
    # More private matters, so a large cast of souls with no deed behind their
    # secret does not read the same lines over (secret_guard_probe's 85% check;
    # the five deed stand-ins above are now reserved for trait-backed souls).
    ("I still owe the {trade} {sh} pence for the cloak on my back, and for "
     "{dur} I have gone the long way round so as not to pass his door.", 16, "coin"),
    ("I promised my mother on her last night that I would keep the peace with my "
     "brother. We have not spoken since the {season} {when}, and I tell the "
     "household the quarrel was his.", 18, "kin"),
    ("I tell everyone I learned my trade from a master in the town. I learned it "
     "from the {trade} two villages over, {when}, in a single {season}.", 18, "pride"),
    ("I was asked to stand witness for the {trade} at the moot {when} and sent "
     "word I was sick abed. I was not. I was afraid of the man he had quarrelled "
     "with, and he lost his case for want of me.", 18, "shame"),
    ("My hands have shaken for {dur}, worst in the cold of the {season}, and I "
     "keep them in my sleeves at table so that no one marks it.", 20, "body"),
    ("I kept a ribbon dropped at the fair {when} by someone I never spoke to, "
     "and I have it still, folded in a cloth at the bottom of my chest, three "
     "winters and more.", 14, "love"),
    ("I have been saying for {dur} that I will buy a mule of my own. I put by {sh} "
     "pence for it {when} and spent it on drink the same {season}.", 18, "pride"),
    ("I cannot swim, and when the {trade}'s boy went into the mill-race {when} I "
     "shouted for others and stayed on the bank. He came out alive; I have never "
     "said why I stood back.", 16, "shame"),
    ("I gave my word to the {trade} {when} that I would speak for him to the "
     "reeve, and I never did. He thinks the reeve refused him.", 18, "kin"),
    ("For {dur} my knees have failed me on the stair and I have slept below in "
     "the {season} so that nobody sees me climb.", 30, "body"),
    # Sterile / Fecund: the trait's own matter, never another failing.
    ("I have known since the {season} {when} that I will never get a child. The "
     "midwife told me so and I paid her {sh} pence to say nothing of it to anyone.", 18, "sterile"),
    ("For {dur} I have let the household believe a child will come in good time. "
     "I know it will not, and I have not said so to a living soul.", 18, "sterile"),
]


# The ONLY hidden traits whose dealt drama is itself religious — the ones the
# exemption below was ever meant for. A Witch's rites, a Heretic's wrong creed,
# a Possessed soul's demons and a Vampire's unholy hunger cannot be written
# without faith words, so the guard must not strip them.
#
# EVERY OTHER hidden trait is NOT exempt, and this is the 2026-08-01 fix. The
# exemption used to be "has ANY hidden trait", which is most of the cast — and
# the model spends that licence on the one trope it loves. Measured on
# wraithmoorwold: three souls shipped a secret Christianity they were never
# dealt, and every one of them got through on a hidden trait with nothing
# whatever to do with faith — Narcissist, Against Nature, Sterile. One of the three
# was the PLAYER, so the trope landed on the intro's Whispers page, which is the
# single most-read secret in the game. An Against Nature secret is a lover; a
# Sterile woman's is her empty cradle. Neither needs a hidden Christ.
_FAITH_TRAITS = {"Witch", "Heretic", "Possessed", "Vampire"}


# --- the same guard, on the MEMORIES ------------------------------------------
# THE SECRET WAS SWAPPED AND ITS CORROBORATION SHIPPED ANYWAY.
#
# _guard_secret cleans exactly one field. The enrichment call that writes a
# secret writes the MEMORIES in the same breath, and it makes them agree with
# each other — so a soul caught inventing a hidden Christ kept every memory
# that proved it. From live play: the player's twin was dealt no secret faith,
# drew a faith secret, had it replaced with a stand-in about not being able to
# read — and still carried a long-term memory of finding a cross and praying
# in Latin. Two halves of one soul disagreeing on the page, which is worse
# than either half alone. ("It's ridiculous that it keeps happening!")
#
# The rule is faith-AGNOSTIC so a new religion needs no edit here:
#   * a memory naming a faith that is NEITHER the soul's own NOR one the dice
#     dealt them in secret is a faith they do not have, and
#   * CONCEALED observance of any faith at all implies a secret faith — which,
#     with no secret_religion_id, the dice never dealt.
# Open devotion in the soul's OWN faith is untouched: a pious Catholic
# remembering mass is not a bug, it is the setting.
_CONCEALED_RX = re.compile(
    r"(?i)\b(in secret|secretly|in private|privately|where none|where no one"
    r"|told no one|never told|never spoke of|speaks? of it to no one"
    r"|hidden|hides?|hid|concealed?|conceals"
    r"|by night|at night, alone|alone in|unseen|no one knows|nobody knows"
    r"|dare not|dares not|if anyone knew|if any knew|would be damned"
    r"|would damn|kept it from|keeps it from|behind a locked|under (?:the|her|his) )")

# The tells a catalog entry cannot supply: the vocabulary of a faith's
# PRACTICE. Extending is optional — a religion absent from this map is still
# covered by its catalog name, adjective and dedications.
_FAITH_PRACTICE_TELLS = {
    "rel_catholic": ("christ", "christian", "christendom", "crucifix",
                     "rosary", "latin", "vespers", "matins", "communion",
                     "gospel", "psalter", "baptism", "baptised", "baptized",
                     "christened", "pope", "confession", "paternoster"),
    "rel_orthodox": ("christ", "christian", "icon", "icons", "patriarch",
                     "iconostasis"),
    "rel_sunni": ("allah", "quran", "koran", "imam", "mosque", "muezzin",
                  "ramadan"),
    "rel_jewish": ("torah", "talmud", "rabbi", "synagogue", "sabbath",
                   "hashem", "yahweh", "kosher"),
    "rel_norse": ("odin", "thor", "valhalla", "runes", "rune", "valkyrie"),
    "rel_slavic": ("perun", "veles", "mokosh"),
    "rel_cathar": ("bogomil", "consolamentum"),
    # P6 lore (Opus): distinct words only - a common one would flag ordinary
    # secrets as faith secrets.
    "rel_matriarchal": ("moon-mother", "moonrite", "sisterhouse",
                        "moon temple", "eldest sister"),
    "rel_atheism": ("atheist", "godless", "unbeliever", "unbelief"),
}


def _faith_words_by_id():
    """faith_id -> the words that NAME or BETRAY that faith. Built from the
    catalog (so a new religion is covered the moment it is added) plus the
    practice tells above."""
    out = {}
    try:
        from db import religion_catalog as _rc
        for key, e in _rc.CATALOG.items():
            words = set()
            for token in (e.get("name") or "").split():
                t = token.lower().strip(".,")
                if len(t) > 3 and t not in _DERIVED_STOPWORDS:
                    words.add(t)
            adj = (e.get("adjective") or "").strip().lower()
            if len(adj) > 3 and adj not in _DERIVED_STOPWORDS:
                words.add(adj)
            for ded in e.get("dedications") or []:
                ded = ded.strip().lower()
                if ded and (ded.startswith("st.") or " " not in ded):
                    if len(ded) > 3 and ded not in _DERIVED_STOPWORDS:
                        words.add(ded)
            words |= set(_FAITH_PRACTICE_TELLS.get(key, ()))
            out[key] = words - _DERIVED_STOPWORDS
    except Exception as exc:
        print(f"[secrets] faith word map unavailable: {exc}")
    return out


_FAITH_WORDS_BY_ID = None


def _alien_faith_rx(own_id, secret_id):
    """A pattern matching the faiths this soul does NOT hold, openly or in
    secret. None when there is nothing to forbid."""
    global _FAITH_WORDS_BY_ID
    if _FAITH_WORDS_BY_ID is None:
        _FAITH_WORDS_BY_ID = _faith_words_by_id()
    mine = set()
    for fid in (own_id, secret_id):
        if fid:
            mine |= _FAITH_WORDS_BY_ID.get(fid, set())
    alien = set()
    for fid, words in _FAITH_WORDS_BY_ID.items():
        if fid in (own_id, secret_id):
            continue
        alien |= words
    alien -= mine
    if not alien:
        return None
    return re.compile(r"(?i)\b(" + "|".join(re.escape(w) for w in
                                            sorted(alien, key=len, reverse=True))
                      + r")\b")


# THE ONE GOD is not every faith's (bf1104c, report 164555: a Sisters-of-the-
# Moon countess "waited three moons for a sign from God"). Capital-G God, said
# of a soul whose faiths, open and secret, are none of the God-keeping ones.
# Case-SENSITIVE on purpose: "the gods" and "a god of the hearth" are a pagan's.
_ONE_GOD_FAITHS = frozenset({"rel_catholic", "rel_orthodox", "rel_sunni",
                             "rel_jewish", "rel_cathar"})
_ONE_GOD_RX = re.compile(r"\bGod(?:'s)?\b")


def _alien_god(text, own_id, secret_id):
    """True when `text` calls on God and neither of the soul's faiths keeps
    Him. A soul with no faith on record yet is not judged."""
    if not text or not (own_id or secret_id):
        return False
    if {own_id, secret_id} & _ONE_GOD_FAITHS:
        return False
    return bool(_ONE_GOD_RX.search(str(text)))


def _memory_betrays_faith(text, alien_rx, has_secret_faith):
    """Does this memory assert a faith the dice never dealt? Returns the
    reason string, or None to keep it."""
    t = str(text or "")
    if not t:
        return None
    if alien_rx is not None:
        m = alien_rx.search(t)
        if m:
            return f"names another faith ({m.group(1)!r})"
    if not has_secret_faith and _FAITH_SECRET_RX.search(t) \
            and _CONCEALED_RX.search(t):
        return "hidden observance with no dealt secret faith"
    return None


def guard_memories(char, data):
    """Strip the memories that corroborate a faith this soul was never dealt.

    Runs beside _guard_secret, on the same payload, for the same reason —
    and deliberately drops rather than rewrites: a memory list is allowed to
    be one shorter, and an invented one is worth nothing."""
    if _FAITH_TRAITS.intersection(getattr(char, "hidden_traits", None) or []):
        return 0
    own = getattr(char, "religion_id", None)
    sec = getattr(char, "secret_religion_id", None)
    alien_rx = _alien_faith_rx(own, sec)
    dropped = 0
    for key in ("long_term_memories", "edge_memories"):
        kept = []
        for m in data.get(key) or []:
            why = None
            if isinstance(m, dict):
                why = _memory_betrays_faith(m.get("summary"), alien_rx,
                                            bool(sec))
            if why:
                dropped += 1
                print(f"      * memory dropped for {char.name}: {why} "
                      f"— {str(m.get('summary'))[:70]!r}")
                continue
            kept.append(m)
        data[key] = kept
    return dropped


# The stand-ins that confess a DEED (a bedding, a theft, a fraud): only a soul
# whose hidden trait backs that kind of deed may be handed one.
_DEED_TEMPLATE_STARTS = ("I lay with", "For {dur} I shorted", "I have taken {head} of the lord's deer",
                         "I borrowed a good axe", "I moved the boundary stone")


def _fallback_secret(char):
    """A concrete stand-in secret for one soul: an event with a date, a
    duration, an amount and a reason — never a mood.

    Deterministic on the soul's id, so a re-run writes the same secret and the
    dossier does not change under the player. Every '{yrs} years ago' is bounded
    by the soul's own age, so nobody confesses to a theft committed before they
    could walk."""
    rng = random.Random(f"secretfix:{char.id}")
    age = int(getattr(char, "age", None) or 30)
    fem = str(getattr(char, "gender", "") or "").lower().startswith("f")

    # How far back the event may sit: it must have happened to someone old
    # enough to have done it. Templates carry their own age floor besides, and
    # if a soul is too young for any of them the mildest one is the floor.
    usable = [tf for tf in _FALLBACK_TEMPLATES if age >= tf[1]]
    if not usable:
        usable = [min(_FALLBACK_TEMPLATES, key=lambda tf: tf[1])]
    # THE STAND-IN SHOULD BE THE SAME KIND OF DEED the dice dealt, or the
    # soul's own memories — written in the same breath as the secret now —
    # describe one crime while the secret confesses another.
    wanted = set()
    for t in (getattr(char, "hidden_traits", None) or []):
        wanted.update(_FALLBACK_DOMAIN_FOR_TRAIT.get(t, ()))
    if wanted:
        matched = [tf for tf in usable if tf[2] in wanted]
        if matched:
            usable = matched
    else:
        # THE SOUL'S OWN DOMAIN FIRST (user, 2026-10-20: "this one says love and
        # is about deer"). The stand-in is filed under the domain the dice dealt
        # this soul, so it must be written from that domain's own lines.
        own = _secret_domain_key_of(char.id) if getattr(char, "id", None) else None
        if own:
            mine = [tf for tf in usable if tf[2] == own
                    and not tf[0].startswith(_DEED_TEMPLATE_STARTS)]
            if mine:
                usable = mine
        # A SOUL WITH NO TRAIT BEHIND A DEED IS NEVER HANDED ONE (drama arcs,
        # 2026-10-20): the forge deals every affair and crime as a real deed,
        # and these stand-ins confessed adultery ("the reeve's wife") and
        # poaching for souls the dice dealt neither. Private matters only.
        quiet = [tf for tf in usable if not tf[0].startswith(_DEED_TEMPLATE_STARTS)]
        if quiet:
            usable = quiet
    template, floor = rng.choice(usable)[:2]

    # How far back the event may sit is the TEMPLATE's floor, not a flat one:
    # bounding by (age - 14) let a woman of 28 confess to moving a boundary
    # stone fourteen years ago, which she did at fourteen.
    yrs = rng.randint(1, max(1, min(age - floor, 24)))
    when = "a year ago" if yrs == 1 else f"{_NUM_WORDS[yrs]} years ago"
    trade = rng.choice(_FALLBACK_TRADES)
    lover_trade = rng.choice([t for t in _FALLBACK_TRADES if t != trade])
    return template.format(
        when=when,
        season=rng.choice(_FALLBACK_SEASONS),
        dur=rng.choice(["two winters", "three winters", "a year and a half",
                        "the better part of four years", "six or seven years",
                        "near a decade"]),
        sh=rng.choice(["seven", "nine", "eleven", "fourteen", "nineteen",
                       "twenty-three", "thirty-one", "two pounds and six"]),
        head=rng.choice(["two", "three", "four", "half a dozen"]),
        trade=trade,   # BARE — templates supply the article
        # A partner named only by their place in the village: specific enough to
        # be a real person, invented enough to contradict no kin edge.
        lover=(f"the {lover_trade}" if fem else f"the {lover_trade}'s wife"),
        lover_end=rng.choice(
            ["he took fright and ended it", "his wife grew suspicious",
             "he moved away at Michaelmas",
             "I could not carry the lying any longer"] if fem else
            ["she took fright and ended it", "her husband began asking questions",
             "they moved away at Michaelmas",
             "I could not carry the lying any longer"]),
    )


def _guard_living_parents(char, secret):
    """Replace a secret that claims a living parent is dead."""
    if not secret:
        return secret
    living = getattr(char, "_living_parents", None) or ()
    for par in living:
        pat = (
            rf"\bmy\s+{par}\b[^.!?;]{{0,45}}\b(?:died|dead|passed\s+away|buried|grave|deathbed|killed|perished)\b"
            rf"|\b(?:death|burial|funeral|grave|passing)\s+of\s+my\s+{par}\b"
            rf"|\bmy\s+(?:late|dead)\s+{par}\b"
        )
        if re.search(pat, secret, re.IGNORECASE):
            fallback = _fallback_secret(char)
            print(f"      * secret for {char.name} claimed a living {par} was dead "
                  f"— replaced ({secret[:60]!r}...)")
            return fallback
    return secret


def _guard_secret(char, secret):
    """A faith-flavoured secret on a soul the dice dealt NO secret faith is the
    model's oldest trope (secretly-prays-to-Christ) — swap it for a grounded
    stand-in rather than ship it. Two kinds of soul are exempt, because for them
    the words are the dealt drama and not the trope: one whose HIDDEN TRAIT is
    itself religious (_FAITH_TRAITS — a Witch's rites), and one whose secret the
    dice gave a SECOND PERSON (secret_partner): the deed is fixed, and a stand-in
    naming nobody contradicts the IS_LOVER edge, the shared history and the
    partner's own memory. Earth 12 (2026-09-05) shipped exactly that — the
    player's "I have shared my bed with Basilia, my sister…" tripped a faith word
    and came back as a template about the carter's wife. Children keep whatever
    innocence they wrote.

    NOT exempt: any other hidden trait. "Exempt anyone with a hidden trait" was
    this guard's ORIGINAL rule, and it is what let three undealt Christian
    secrets ship on wraithmoorwold (2026-08-01, pinned in secret_guard_probe) —
    Narcissist, Sterile and Against Nature read as "most of the cast".

    A false positive costs one soul its written secret and gives it a plain
    human one instead; a false negative ships a hidden Christ the dice never
    dealt. The trade is deliberate and it is not close."""
    secret = _guard_living_parents(char, secret)
    if (not secret or getattr(char, "secret_religion_id", None)
            or (char.age or 0) < 13):
        return secret
    if getattr(char, "secret_partner", None):
        return secret
    # A SECRET DEALT FROM A DEED (db/past_dealer, `secret_deed`) is exempt for
    # the same reason (Argon finding 5): its deed, partner or victim and
    # year are fixed, and _fallback_secret would swap them for an invented
    # stranger ("the miller's wife") the record has never heard of.
    if getattr(char, "secret_deed", None):
        return secret
    # A faith-trait soul (a Vampire, a Witch) may speak of holy things in its
    # secret - but not of ANOTHER faith's: the exemption used to wave through
    # a Sterile secret's "sign from God" on a pagan vampire (bf1104c, report
    # 164555), because the soul also held Vampire.
    own = getattr(char, "religion_id", None)
    sec = getattr(char, "secret_religion_id", None)
    alien_rx = _alien_faith_rx(own, sec) if (own or sec) else None
    alien = ((alien_rx is not None and alien_rx.search(secret))
             or _alien_god(secret, own, sec))
    if _FAITH_TRAITS.intersection(getattr(char, "hidden_traits", None) or []) \
            and not alien:
        return secret
    if not alien and not _FAITH_SECRET_RX.search(secret):
        return secret
    fallback = _fallback_secret(char)
    print(f"      * secret for {char.name} was faith-flavoured with no dealt "
          f"secret_faith — replaced ({secret[:60]!r}...)")
    return fallback


def _floor_score(conn, table, a_id, b_id, floor):
    """Make A's `table` score toward B at least `floor`, edge or no edge.

    Read-then-write in PYTHON rather than a correlated EXISTS or a MERGE:
    Kuzu answers correlated EXISTS differently on different worlds (AGENTS.md,
    Kuzu law 1), and there is no MERGE for a rel table here.
    """
    try:
        res = conn.execute(
            f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) "
            # ORDER BY before LIMIT (AGENTS.md query law) — parallel edges
            # would otherwise be read in arbitrary insertion order.
            "RETURN r.score ORDER BY r.score DESC LIMIT 1", {"a": a_id, "b": b_id})
        if res.has_next():
            cur = res.get_next()[0] or 0
            if cur < floor:
                conn.execute(
                    f"MATCH (a:Character {{id: $a}})-[r:{table}]->"
                    f"(b:Character {{id: $b}}) SET r.score = $s",
                    {"a": a_id, "b": b_id, "s": floor})
        else:
            conn.execute(
                f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                f"CREATE (a)-[:{table} {{score: $s}}]->(b)",
                {"a": a_id, "b": b_id, "s": floor})
    except Exception as exc:
        print(f"[secrets] {table} floor {a_id}->{b_id} skipped: {exc}")


def write_secret_pair_edges(conn, realm, player_id=None):
    """Make the graph agree with the scandal the dice dealt.

    For every pair `assign_secret_partners` chose: a lover bond, and an
    attraction and opinion warm enough for the engine's own eligibility rule
    (`lover_half_eligible`: attraction >= 80, opinion >= LOVER_MIN_OPINION).
    Without this the affair exists only as English -- which is exactly the
    state earth-9 shipped in, where the player's secret named his twin and the
    graph knew nothing of her.

    DIRECTION IS NOT COSMETIC. The player holds no outward relationship edges
    at all -- measured on earth-9: 0 outgoing ATTRACTION_TO / OPINION_OF /
    IS_LOVER against 62 / 91 / 2 incoming -- and the existing lover pass
    writes NPC->player only (see lover_stmt above). NPC pairs get both
    directions, as they already do.
    """
    pairs = list(getattr(realm, "secret_pairs", None) or [])
    if not pairs:
        return 0
    # THE PLAYER MUST BE KNOWN. With player_id None, both branches below fall
    # to `else` and write BOTH directions — including an outward edge from the
    # player, which this whole function exists to avoid (measured: the player
    # holds 0 outgoing ATTRACTION_TO / OPINION_OF / IS_LOVER in every world).
    # Find him rather than trust the default.
    if not player_id:
        try:
            res = conn.execute(
                "MATCH (c:Character) WHERE 'Player' IN c.roles "
                "RETURN c.id ORDER BY c.id LIMIT 1")
            if res.has_next():
                player_id = res.get_next()[0]
        except Exception as exc:
            print(f"[secrets] player lookup failed, refusing to write "
                  f"lover edges blind: {exc}")
            return 0
        if not player_id:
            print("[secrets] no player found; lover edges not written")
            return 0
    made = 0
    for a_id, b_id, trait in pairs:
        try:
            def one_way(src, dst):
                res = conn.execute(
                    "MATCH (a:Character {id: $a})-[r:IS_LOVER]->"
                    "(b:Character {id: $b}) RETURN a.id ORDER BY a.id LIMIT 1",
                    {"a": src, "b": dst})
                if not res.has_next():
                    conn.execute(
                        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                        "CREATE (a)-[:IS_LOVER]->(b)", {"a": src, "b": dst})
                _floor_score(conn, "ATTRACTION_TO", src, dst, 80)
                _floor_score(conn, "OPINION_OF", src, dst, LOVER_MIN_OPINION)

            if b_id == player_id:
                one_way(a_id, b_id)
            elif a_id == player_id:
                one_way(b_id, a_id)
            else:
                one_way(a_id, b_id)
                one_way(b_id, a_id)
            made += 1
        except Exception as exc:
            print(f"[secrets] pair edges skipped ({trait}): {exc}")
    return made


def lord_circle_eager_ids(realm, player_id=None):
    """Every soul the forge declared met to the lord that the tier pass must
    force EAGER (written at world-gen): the foreign picks (`gen_met_extra`),
    every bonded soul (`player_bonds`) and every acquaintance of his own keep
    (`gen_lord_acquaintances`, sprinkle_lord_acquaintances). A soul marked
    HAS_MET must be a written one, never a met placeholder."""
    ids = {c for c, _k, _n in getattr(realm, "gen_met_extra", None) or []}
    ids |= {c for c, _k, _n in getattr(realm, "player_bonds", None) or []}
    ids |= {c for c, _n in getattr(realm, "gen_lord_acquaintances", None) or []}
    # HIS SECRET'S PARTNER (Neon + Carbon, 11-22): an affair the forge deals
    # him - a courtier's wife, a soul of the liege's court - is met and its
    # deed written, so the partner must be written too, wherever she lives.
    _pid = player_id
    if _pid:
        for a, b, _t in getattr(realm, "secret_pairs", None) or []:
            if _pid in (a, b):
                ids.add(b if a == _pid else a)
    return ids


def write_kin_lover_deeds(conn, player_id):
    """The lord's starting lover is his BLOOD KIN: mint the deed (user,
    2026-10-18). Until now only the secret-partner path ('Incestuous') ever
    made one, so a sister who cleared the lover bar (the -80 kin penalty
    lowers her attraction, it does not forbid her) was IS_LOVER with no crime
    on the books anywhere.

    Through the SAME door that path uses (`secret_store.add_and_write` ->
    `deeds.write_entries`): a token 'Incestuous' entry with the partner, which
    becomes kind 'intimacy' with fact 'kin' (law: incest, by the county's
    church or moot). Both parties hold a sentence of it, as a secret pair's
    do; the sentence is `deeds.render_secret`'s fixed narration, never a
    model call. The deed id is the secret path's own (`_secret_deed_id`), so a
    pair that is ALSO a dealt secret pair is skipped (its model-written
    sentences stand) and a re-run is a no-op. Reads the graph, so it runs
    after the COMMIT and after the deed schema exists. A non-kin lover gets
    nothing here, exactly as before. Returns the number of deeds minted."""
    from db import deeds as _dd
    if not player_id:
        return 0
    res = conn.execute(
        "MATCH (c:Character)-[:IS_LOVER]->(p:Character {id: $p}) "
        "RETURN DISTINCT c.id, c.name ORDER BY c.id", {"p": player_id})
    lovers = []
    while res.has_next():
        r = res.get_next()
        lovers.append((r[0], r[1] or ""))
    pr = conn.execute("MATCH (c:Character {id: $p}) RETURN c.name", {"p": player_id})
    lord_name = (pr.get_next()[0] if pr.has_next() else "") or ""
    made = 0
    for cid, name in lovers:
        facts = _dd.intimacy_facts(conn, cid, player_id)
        if "kin" not in facts:
            continue
        entry = {"kind": "Incestuous", "with": player_id}
        if _dd.get(conn, _dd._secret_deed_id(cid, entry, 0)):
            continue          # already a deed: a dealt secret pair's own
        deed = {"kind": "intimacy", "facts": facts}
        mine = _dd.render_secret(conn, cid, deed, inv=[(player_id, "partner")],
                                 names={player_id: lord_name})
        his = _dd.render_secret(conn, player_id, deed, inv=[(cid, "partner")],
                                names={cid: name})
        if not mine or not his:
            continue
        _secrets.add_and_write(conn, cid, mine, kind="Incestuous", with_id=player_id)
        _secrets.add_and_write(conn, player_id, his, kind="Incestuous", with_id=cid)
        print(f"      * the lord's lover {name} is his kin: the incest deed is minted")
        made += 1
    return made


# --- where `apply_shared_secrets` used to be ---------------------------------
# A secret with two people in it still belongs to both of them; NOTHING here
# reads the prose back to find out who the second soul was any more.
#
#   * WHO it is with is chosen by the dice, before enrichment, by
#     `assign_secret_partners` — and the model is TOLD the name, rather than
#     being left to pick (left free it once chose a one-year-old sister).
#   * The GRAPH half — the IS_LOVER edge and the attraction floor on both
#     sides — is `write_secret_pair_edges`.
#
# What lived here was a regex scan (`_MUTUAL_ACT_RX`) over the written secret,
# plus a kin-word mirror that retold A's prose in B's mouth. It was MEASURED
# DEAD: on earth-9, 0 of the realm's 37 secrets matched the scan at all,
# because the generator's voice had drifted to the third person while the
# regex still looked for "lay with" and "together we". Every mutual secret in
# every world forged since that drift was one-sided. Deleted 2026-09-03.


def audit_faith_secrets(conn):
    """Every soul in a BUILT world whose secret reads as a faith the dice never
    dealt them. The guard runs at enrichment; this is how you check it held,
    on a world that already exists (the leak was found exactly this way).

    Returns [(name, hidden_traits, secret)] — empty is the healthy answer.
    """
    dealt = set()
    try:
        res = conn.execute("MATCH (c:Character)-[:SECRETLY_FOLLOWS]->(:ReligionNode) "
                           "RETURN c.id")
        while res.has_next():
            dealt.add(res.get_next()[0])
    except Exception:
        pass  # no lazy table yet = nobody was dealt one
    out = []
    # The secrets are Deeds (db/deeds.py): the souls that hold a sentence of
    # their own on a deed, each read through the one door.
    res = conn.execute("MATCH (c:Character)-[r:INVOLVED_IN]->(:Deed) "
                       "WHERE r.text <> '' "
                       "RETURN DISTINCT c.id, c.name, c.hidden_traits "
                       "ORDER BY c.id")
    while res.has_next():
        cid, name, hidden = res.get_next()
        if cid in dealt or _FAITH_TRAITS.intersection(hidden or []):
            continue
        secret = _secrets.read(conn, cid)
        # EVERY secret this soul keeps is screened, and the leaking one is what
        # is reported — a list whose SECOND entry is a faith trope leaks just
        # as loudly as its first.
        for _text in _secrets.texts(secret):
            if _FAITH_SECRET_RX.search(_text):
                out.append((name, list(hidden or []), _text))
    return out


# --- THE FIELD RULES, IN ONE PLACE --------------------------------------------
# These were local literals inside run_pipeline's adult/child system prompts.
# The merged one-call-per-soul prompt (db/whole_soul.py) needs the very same
# rules, and a second copy of them is how two prompts drift apart — so they are
# hoisted here, byte for byte, and the prompts below reference them. There is
# exactly ONE copy of this text in the codebase.
#
# The only line that is NEW is the `twin_appearance` rule: twins used to be
# guaranteed to ride in ONE request, which a one-soul-per-call pass cannot do.
# The first twin's finished description is handed to the second as canon
# instead, and this line is what tells the model to honour it.
ADULT_FIELD_RULES = (
    "CRITICAL RULES FOR PROFILE FIELDS:\n"
    "1. personality_description: TWO OR THREE SENTENCES of specific, observable behaviour — how THIS ONE PERSON acts and speaks, never a category they belong to. Give particulars a witness could point at: what their hands do while they talk, what subject they always steer back to, what they cannot let pass without comment, how they behave when they want something from you, what they are like to work beside. A sentence that would fit a hundred other souls of the same age and station has FAILED — naming their station and a generic disposition is not a description of a person. Their long-term traits and any neurodivergence (ADHD, Autism, Narcissist, Schizoid) drive it; fluctuating stats (stress, mood, health) never appear.\n"
    "2. physical_description: Write a highly detailed, matter-of-fact, objective sensory description (build, hair, eye color, height, noticeable feature) in plain terms without poetic metaphors. Its degree of beauty or ugliness MUST track the profile's physical_traits: Beautiful/Handsome or Comely -> genuinely fair; Homely -> plain; Hideous -> unsparingly so; Strong/Frail/Albino/Dwarf/Giant -> that build, plainly. If NO appearance trait is listed, give ordinary, unremarkable features — small human variety is welcome (a bent tooth, weathered hands, a squint) but invent NO disfigurement, pox-scarring, or striking beauty the dice did not deal. The profile's 'physique' line is CANON: the height, weight, build, shoulders/arms/waist, its lower-body line (hips, legs) where it gives one, hair length and colour, eye shape and colour, face shape and complexion in your physical_description MUST match it — translate it into plain period prose, adding only small texture it does not contradict. Every body part the physique line names carries the word the line gives THAT part, and no other: a part the line calls average is said as average or left unsaid, a word the line gave one part is never moved to another, and no part's shape is guessed from the build, the weight or the age. The lower body is noted the way a tailor would note it — as plainly and briefly as the shoulders, never dwelt on. Where the profile carries 'face_flaws', those features are CANON exactly like the physique line: write them into the face in physical_description, plainly and at their full severity.\n"
    "3. " + DRESS_BY_STATION + "\n"
    "4. Goals must be exactly 3: Trait-driven Primary Ambition, Secondary Personal Ambition, and Mundane Everyday Target.\n"
    # FAITH IS NOT SOLD HERE ANY MORE. This rule used to call a
    # secret faith "the strongest secret of all" and spend three
    # clauses on how damning it would be — then forbid it. The model
    # takes encouragement far better than prohibition, so the praise
    # was doing more work than the ban: it primed the trope and the
    # ban tried to hold it back. The faith clause is now one flat
    # conditional line with no colour on it at all, and the WEIGHT
    # has moved to what we do want — the trait, the domain, the
    # particulars.
    "5. secret: Where the profile carries a 'secret_deed', rule 5c governs. Otherwise revolve it around this soul's HIDDEN TRAIT when they have one (see their hidden_traits). A hidden scandalous ACT (Thief, Adulterer, Murderer, Embezzler, Traitor, Witch, etc.) -> the concrete, grounded story behind the deed, carrying the PARTICULARS demanded above: who it was done to or with, when it began, how long it ran, how much, and who might know. A hidden personality CONDITION (ADHD, Schizoid, Sociopath, etc.) -> a quieter secret about what they privately hide or wrestle with, not a crime. A profile with a 'secret_domain' field: write their small private secret INSIDE that domain, grounded in THIS soul's trade, kin and memories -- small and human, no dark drama the dice did not deal, but held to the SAME standard of particulars: a season or a year, an amount, a person or a role, and a reason. The best secrets here are ordinary and human: coin owed, a debt hidden, a promise broken, a cowardice nobody saw, a body failing quietly; a bedding or a crime is never one of them, because the realm deals those as deeds and names them in the profile; nor is another soul's crime. The secret is this soul's own matter, and anyone else in it is named by trade or kinship, never given a name the profile does not hold. Write faith-related secrets ONLY when the profile carries a 'secret_faith' field; with no such field, faith plays no part in this soul's secret. Write it in the first person, as this soul holds it. Never leave the secret empty.\n"
    "5b. secret_partner: when the profile carries one, THAT PERSON and no other is who the secret is with. Name them in the secret. Do not choose a different soul, do not add a second party, and name nobody else in it. Their age and sex are given, and `since` is the year it began: the deed has stood between those two from that year to this, and the secret says so. The memory that is the doing of it happened in `since` or after, so its `age_at` is `age_at_since` or older. (The realm decides who and when; you only tell it.) If secret_partner carries is_your, that is what they are to you — name the kinship by that word and no other.\n"
    # 5c (2026-10-20, drama arcs Stage S). The past is dealt BEFORE this call
    # (db/past_dealer.py) and the secret is chosen from it, so the model tells a
    # deed that truly happened instead of inventing one: invented secrets named
    # people who did not exist ("a stable boy, Thomas") and crimes with no deed
    # behind them. Every key of secret_deed is optional except kind and year.
    + SECRET_DEED_RULE +
    "5d. living_kin: Every relative listed in living_kin is alive today; never describe any of them as dead, buried, or lost to the grave.\n"
    "6. voice_profile: One plain sentence on how THIS soul actually speaks in period English -- clipped or voluble, blunt or deferential, a plain commoner's tongue or a measured noble's; a concrete quirk if any. No modern register.\n"
    "8. The profile's 'faith', 'station', 'title' and 'values' are FACTS about this soul, not suggestions: the goals and memories should sit inside that life. 'values' are the virtues this soul ADMIRES (they may fall short of them) -- let the personality and goals lean toward them, never contradict them.\n"
    + WORK_AND_SKILLS_RULES +
    "7. twin_of: When the profile carries a 'twin_of' field, this soul is a TWIN of the named sibling(s), born on the same day — a defining fact. State it plainly in the physical_description and let a memory or the personality touch on the twinhood. How alike the twins look is the physique line's to say, not yours: describe this soul from its OWN physique line, as rule 2 requires of every soul. Only a twin whose profile carries twin_appearance (rule 7b) is an identical twin.\n"
    "7b. twin_appearance: when the profile carries one, it is their twin's finished description and is CANON — match its build, its colouring and its cast of face exactly, and differ only in small marks.\n"
    "7c. looks_age: when the profile carries one, this soul's body stopped ageing at that age: its physical_description shows a person of that age, whatever its years.\n\n"
)

CHILD_FIELD_RULES = (
    "CRITICAL CHILDHOOD RULES:\n"
    "1. Under no circumstances give a child any mature, sexual, romantic, political, or alcohol-related secrets/goals/memories. Keep everything innocent and wholesome.\n"
    "2. Goals must be exactly 3: Childhood dream, social mischief (e.g. steal a pastry, avoid tutor), and mundane everyday play target.\n"
    "3. secret: An innocent, scandalous-to-a-child secret or minor childhood mischief (e.g. broke a wooden cup, hid a frog in a shoe, ate sugar plums).\n"
    "4. personality_description: Childish, play-loving, sweet, or avoidant demeanor.\n"
    "5. physical_description: Scraped knees, chubby cheeks, missing baby teeth, messy hair. The profile's 'physique' line is CANON — match its height, build, hair and eye colouring, and face exactly; the childhood texture rides on top. Where the profile carries 'face_flaws', those features are CANON exactly like the physique line: write them into the face in physical_description, plainly and at their full severity.\n"
    # Was: "Simple linen shifts, worn woolen hood, stained collar" — which
    # dressed EVERY child as a pauper, noble heirs included.
    "6. " + DRESS_BY_STATION + "\n"
    "7. twin_of: When the profile carries a 'twin_of' field, this child is a TWIN of the named sibling(s), born on the same day. Say so in the physical_description and let a memory or bit of mischief involve the twin. How alike the twins look is the physique line's to say, not yours: describe this child from its OWN physique line. Only a twin whose profile carries twin_appearance (rule 7b) is an identical twin.\n"
    "7b. twin_appearance: when the profile carries one, it is their twin's finished description and is CANON — match its build, its colouring and its cast of face exactly, and differ only in small marks.\n\n"
)


def _prose_to_sheet(char, text):
    """The written physical_description made to agree with the soul's own
    sheet (physique.reconcile_prose_to_sheet): the model was handed the sheet
    as canon and still moved words between body parts — hartsvale's lord
    picked a narrow waist and average hips and was written "narrow hips".
    One line per corrected soul, like _guard_secret's."""
    try:
        out, fixes = _phys_taste.reconcile_prose_to_sheet(
            text, getattr(char, "physique", "") or "")
    except Exception as exc:
        print(f"      * physical_description check for {getattr(char, 'name', '?')} "
              f"skipped: {exc}")
        return text
    if fixes:
        said = ", ".join(f"{f} {was!r}->{now!r}" for f, was, now in fixes)
        print(f"      * physical_description for {char.name} said what the sheet "
              f"does not — corrected ({said})")
    return out


def _apply_enrichment(char, data, shadows=None):
    # NO MEMORIES HERE. The shared enrichment completion returns character-sheet
    # fields only; every memory is written by the dedicated per-soul call in
    # db/memory_gen.py, which runs its own compose/clean/guard chain.
    goals = data.get("goals", [])
    if isinstance(goals, str):
        goals = [goals]
    char.goals = [g for g in goals if isinstance(g, str)] if isinstance(goals, list) else []
    char.personality_description = data.get("personality_description", "")
    char.physical_description = _prose_to_sheet(char, data.get("physical_description", ""))
    char.clothing = data.get("clothing", "")
    # THE SECRET IS A LIST (db/secret_store.py). The guard still takes and returns
    # ONE string — it cleans prose, and the faith-trope bug it records is a
    # property of prose — so guard FIRST, then wrap. `kind` records what the
    # secret grew out of, so a later pass can find "her Adulterer secret"
    # without reading the prose back (the mistake the deleted _MUTUAL_ACT_RX
    # scan made); `with` is the partner the dice chose before enrichment.
    _partner = getattr(char, "secret_partner", None) or None
    # "Secret Child" is never THIS secret's kind (the wizard book, E9): its
    # own entry is written by db/lover_child.py, in addition to this one.
    _hidden = [t for t in (getattr(char, "hidden_traits", None) or [])
               if t != _SECRET_CHILD]
    _kind = next((t for t in _hidden if t in _TWO_WAY_TRAITS), None)
    if isinstance(_partner, dict) and _partner.get("trait") in _TWO_WAY_TRAITS:
        # THE PAIR'S OWN TRAIT (round 7): a soul anchored to a partner whose
        # first two-way trait is another (the lord's asked-for lover, given
        # Adulterer by the law) writes the pair's deed, not a second one.
        _kind = _partner["trait"]
    # The lord's Adulterer the law gave him for his asked-for lover
    # (force_player_lover): his entry is that pair's deed, so the two sides
    # of the affair are ONE deed (round 7). Nothing else of his path moves.
    _law_lover = getattr(char, "law_lover", None)
    if not (isinstance(_law_lover, dict) and _kind == _ADULTERER
            and _partner is None):
        _law_lover = None
    if not _kind:
        _kind = _hidden[0] if _hidden else None
    if not _kind and getattr(char, "secret_religion_id", None):
        # A HIDDEN FAITH IS THE SECRET, so the faith is its kind. _build_profile
        # tells the model to write a faith-related secret ONLY for a soul
        # carrying `secret_faith`, so for these souls the secret IS the faith
        # and the religion id is the token a claim can name. Without this they
        # stored kind=None and were the one scandal in the game that no rumour
        # could be tested against -- and a secret faith is the likeliest thing
        # in this world to be whispered about falsely.
        _kind = str(getattr(char, "secret_religion_id", "") or "") or None
    # getattr, NOT char.age — a probe stand-in soul is a SimpleNamespace with no
    # age, and every other read in this function already guards that way. A bare
    # char.age crashed memory_shape_probe outright.
    if not _kind and not getattr(char, "secret_religion_id", None) \
            and (getattr(char, "age", 0) or 0) >= 13:
        # The same condition _build_profile uses to deal a `secret_domain`;
        # the draw is deterministic on the id, so this is the very domain the
        # model was written to. The KEY, not the descriptive line _build_profile
        # sends: `kind` is compared by secret_store.truth_of, and a kind holding
        # a sentence of examples is one no rumour could ever name.
        _cid = getattr(char, "id", "")
        _kind = _secret_domain_key_of(_cid) if _cid else None
    # THE WRITE MERGES (the wizard book, E10): this assigns the WHOLE list, so
    # an entry another pass added (secret_store.PRESERVED_KINDS — the lover's
    # child) is read back first and kept, after this soul's own secret.
    _sd = getattr(char, "secret_deed", None)
    if getattr(char, "no_secret", False):
        # NO SECRET AT ALL (decision round 2: 1 in 5 souls; db/past_dealer
        # chose it). Decided in CODE: whatever the model wrote is discarded,
        # never asked of it (LLM prompt law 3).
        char.secret = _secrets.dump(_secrets.preserved(getattr(char, "secret", None)))
    elif isinstance(_sd, dict):
        # THE CHOSEN DEED (db/past_dealer): the entry names that deed — its
        # token, other party, year and shape — so the words land on it, and
        # an Adulterer with no live partner no longer mints a second, solo
        # `concealment` deed (Argon finding 6c).
        from db import past_dealer as _past_e
        char.secret = _secrets.dump(
            [_past_e.entry_of(_sd, getattr(char, "id", ""),
                              _guard_secret(char, data.get("secret", "")))]
            + _secrets.preserved(getattr(char, "secret", None)))
    else:
        char.secret = _secrets.dump([{
            "text": _guard_secret(char, data.get("secret", "")),
            "kind": _kind,
            "with": (_partner.get("id") if isinstance(_partner, dict)
                     else _law_lover.get("id") if _law_lover else None),
            "since": (_partner.get("since") if isinstance(_partner, dict)
                      else _law_lover.get("since") if _law_lover else None),
        }] + _secrets.preserved(getattr(char, "secret", None)))
    char.voice_profile = data.get("voice_profile", "")


def _whole_soul_ctx(char, profile):
    """The soul-sheet ctx the merged call needs, built exactly the way
    `soul.ensure_soul` builds it — and carrying the sense domains and the
    nature pin that `soul.write_soul` would otherwise have dealt for itself.

    The dice are ALL that exists at this point in genesis: the personality, the
    secret and the goals are what this very call is about to write, so they are
    left out (soul.user_prompt simply omits what it is not given).
    """
    from db import soul as _soul_mod
    traits = list(getattr(char, "visible_traits", None) or [])
    values = list(getattr(char, "values", None) or [])
    ctx = {
        "id": char.id,
        "name": char.name,
        "age": getattr(char, "age", 30),
        "gender": getattr(char, "gender", None) or "Male",
        "station": profile.get("station") or (
            "a noble" if getattr(char, "is_noble", False) else "a commoner"),
        "traits": traits,
        "hidden": [t for t in (getattr(char, "hidden_traits", None) or [])
                   if t != _SECRET_CHILD],   # E9: never dealt to the model
        "values": values,
        "shortfalls": _soul_mod.shortfalls(values, traits),
        "outlook": getattr(char, "outlook", 50),
        "personality": "",
        "secret": "",
        "goals": [],
    }
    likes, dislikes, pin = _soul_mod.deal_sense_domains(char.id, traits)
    ctx["like_domains"] = likes
    ctx["dislike_domains"] = dislikes
    if pin:
        _trait = pin[0]
        ctx["nature_pin"] = (_trait, _soul_mod.TRAIT_PINS[_trait][1])
    return ctx


def _whole_soul_call(client, entry, relationships_map, rules, is_child,
                     twin_appearance=None):
    """ONE CALL, ONE SOUL, WHOLE (db/whole_soul.py).

    The outward sheet, the inner life and the soul's own memories in a single
    completion, replacing the batched enrichment call AND the separate gen-time
    soul call. Returns the raw payload; raises on anything unusable, so the
    caller can fall back to the individual outward-only prompt.
    """
    from db import whole_soul as _ws
    char = entry["char"]
    profile = _build_profile(entry, relationships_map)
    # THE DEAL THE FORGE NEVER MADE. _build_profile carries no memory slots
    # ("memory_gen deals its own") and nothing here ever asked memory_gen, so
    # every forged soul's memories were written from the prose rules alone.
    # One dealer, both doors (memory_gen.deal_memory_slots); the birth year
    # rides with it so the model can count.
    # Past as Deeds (2026-10-19): the forge NO LONGER asks this call for
    # memories (n_memories=0 below). Its souls' memories are written by
    # memory_gen after the Annals, dealt from the soul's own deeds; the two
    # this call used to write were thrown away unread.
    if getattr(char, "dob", None):
        profile["born"] = char.dob.year
    if twin_appearance:
        # Twins can no longer ride in one request, so the first twin's finished
        # description IS the second twin's canon (ADULT_FIELD_RULES rule 7b).
        profile["twin_appearance"] = twin_appearance
    response = client.chat.completions.create(
        model="default",
        messages=[
            {"role": "system", "content": _ws.whole_soul_system(
                rules, is_child=is_child, year=START_DATE.year, n_memories=0)},
            {"role": "user", "content": _ws.whole_soul_user(
                profile, _whole_soul_ctx(char, profile))},
        ],
        response_format={"type": "json_object"},
        temperature=0.8,
        # MEASURED at 8192 tokens to a slot: the worst of four souls used 78%
        # of the slot, prompt included. A ceiling that truncates costs the
        # whole completion, so the headroom stays.
        max_tokens=4096,
        timeout=90.0,
        extra_body={"thinking_budget_tokens": 0},
    )
    return _completion_json(response.choices[0].message)


def _apply_whole_soul(char, data):
    """Split one merged payload three ways.

    The six outward fields go through the SAME `_apply_enrichment` — and so
    through the same `_guard_secret` + `secret_store.dump` path — as they
    always did. `voice` is the old `voice_profile` under its richer name (the
    merged prompt deliberately asks for it once), so it is handed over as
    that and fills the same column.

    The inner life and the memories CANNOT be written here: enrichment runs
    against an in-memory MockCharacter, long before `insert_into_db` opens the
    graph. They are stashed on the char and persisted at injection, where a
    live conn exists.
    """
    from db import soul as _soul_mod
    outward = dict(data)
    outward["voice_profile"] = (data.get("voice")
                                or data.get("voice_profile", "") or "")
    _apply_enrichment(char, outward)
    char._soul_sheet = _soul_mod.clean_soul_shape(
        data,
        list(getattr(char, "visible_traits", None) or []),
        list(getattr(char, "values", None) or []),
        getattr(char, "gender", None) or "Male")
    # The memories are NOT kept (Past as Deeds D4, plan R1): they were written
    # before the Annals recorded this soul's past, so insert_into_db writes
    # them afresh through memory_gen.write_memories_for once the record
    # stands. The prompt still asks for them; changing it is a prompt edit.
    char._whole_memories = []


def _enrich_batch(client, chunk, system_prompt, individual_system, relationships_map,
                  skip_batch=False, whole_rules=None, is_child=False, stats=None):
    """
    ONE enrichment batch, self-contained for a worker thread: group chat
    call -> on any failure, per-character individual fallback -> on that
    failing too, hard defaults. Returns (shadow_refs, batch_ok) with no
    shared mutable state, and NEVER raises. Timeouts are sized for two
    slots decoding concurrently (per-call latency rises under contention;
    a timeout here must not cascade into a fallback storm).

    skip_batch: the coordinator sets this once a group's batch schema has
    proven dead (Gemma has been returning EMPTY completions for the batched
    json_object schema since before the concurrency work — every chunk paid
    for a wasted call before doing the real work individually).
    """
    shadows = []
    done_ids = set()
    batch_ok = False
    if whole_rules is not None:
        # ONE CALL PER SOUL. `chunk` is a single soul, or a TWIN CLUSTER walked
        # IN SEQUENCE — twins can no longer share a request, so the first
        # twin's finished appearance is handed to the second as canon.
        # ONLY AN IDENTICAL TWIN (wg-tweaks T4) is handed its anchor's
        # finished description as canon (rule 7b); a fraternal twin is
        # described from its own sheet. _twin_aware_batches puts the anchor
        # first in the cluster.
        _twin_looks = {}
        for entry in chunk:
            char = entry["char"]
            _twin_look = _twin_looks.get(_twin_anchor_of_char(char))
            try:
                data = _whole_soul_call(client, entry, relationships_map,
                                        whole_rules, is_child, _twin_look)
                _apply_whole_soul(char, data)
                done_ids.add(char.id)
                print(f"   -> Whole soul written: {char.name}")
                print(f"      * Goals: {char.goals}")
                print(f"      * Secret: {_secrets.joined(char.secret)}")
                print(f"      * Memories held for injection: "
                      f"{len(getattr(char, '_whole_memories', None) or [])}")
            except Exception as _wexc:
                print(f"Whole-soul call failed for {char.name}: {_wexc}. "
                      f"Falling back to the individual outward-only prompt...")
            if getattr(char, "twin_ids", None) and getattr(
                    char, "physical_description", ""):
                _twin_looks[char.id] = char.physical_description
        batch_ok = len(done_ids) == len(chunk)
        if batch_ok:
            if stats is not None:
                stats["succeeded"] = stats.get("succeeded", 0) + len(done_ids)
            return shadows, True
    elif not skip_batch:
        try:
            user_prompt = json.dumps([_build_profile(e, relationships_map) for e in chunk], indent=2)
            response = client.chat.completions.create(
                model="default",
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                response_format={"type": "json_object"},
                temperature=0.7,
                frequency_penalty=0.3,
                # 3000 sat right on the edge: a chunk of two wordy souls ran out
                # mid-string ("Unterminated string ... char 9228", wraithmoorwold
                # 2026-08-01) and the whole batch was binned to the individual
                # path — paying for the tokens TWICE. A ceiling that truncates
                # costs far more than the headroom it saves. Still fits the
                # smallest per-slot context (8192 headless) beside a ~3k prompt.
                max_tokens=4096,
                timeout=90.0,
                extra_body={"thinking_budget_tokens": 0}
            )
            data = _completion_json(response.choices[0].message)
            char_enrichments = {item["id"]: item for item in data.get("characters", [])}
            # SALVAGE: apply every soul the model DID return, matched by id, even
            # when it returned the wrong COUNT (it sometimes invents extra souls,
            # or drops one). Only the genuinely-missing fall through to the
            # individual path below — a miscount no longer bins good enrichments.
            for entry in chunk:
                char = entry["char"]
                item = char_enrichments.get(char.id)
                if item is None:
                    continue
                _apply_enrichment(char, item, shadows)
                done_ids.add(char.id)
                print(f"   -> Batch Enriched: {char.name}")
                print(f"      * Goals: {char.goals}")
                print(f"      * Secret: {_secrets.joined(char.secret)}")
            batch_ok = len(done_ids) == len(chunk)
            if batch_ok:
                if stats is not None:
                    stats["succeeded"] = stats.get("succeeded", 0) + len(done_ids)
                return shadows, True
            missing = [e["char"].name for e in chunk if e["char"].id not in done_ids]
            print(f"Batch returned {len(char_enrichments)} for a chunk of {len(chunk)}; "
                  f"salvaged {len(done_ids)}, {len(missing)} to individual ({', '.join(missing)})...")
        except Exception as e:
            print(f"Batch enrichment failed for chunk: {e}. Falling back to sequential individual enrichment...")

    for entry in chunk:
        char = entry["char"]
        if char.id in done_ids:
            continue  # already covered by the batch salvage above
        print(f"   -> Falling back to sequential for: {char.name}...")
        try:
            resp = client.chat.completions.create(
                model="default",
                messages=[
                    {"role": "system", "content": individual_system},
                    {"role": "user", "content": json.dumps(_build_profile(entry, relationships_map), indent=2)}
                ],
                response_format={"type": "json_object"},
                temperature=0.7,
                frequency_penalty=0.3,
                max_tokens=1000,
                timeout=60.0,
                extra_body={"thinking_budget_tokens": 0}
            )
            indiv_data = _completion_json(resp.choices[0].message)
            _apply_enrichment(char, indiv_data, shadows)
            done_ids.add(char.id)
            print(f"      * Successfully sequential-enriched: {char.name}")
        except Exception as ex:
            print(f"      * Failed sequential enrichment for {char.name}: {ex}")
            char.goals = ["Ensure Dynasty Survival", "Secure a loyal ally", "Procure a warm blanket"]
            # SILENCE BEATS A LIE ABOUT SOMEONE. These two used to be branded
            # "Standard demeanor." / "Average build." and the soul was then
            # marked enriched, so the canned text became their permanent
            # character — quoted back to the player as who they are, for ever.
            # Left EMPTY instead: the dialogue prompt falls back to the rolled
            # physique sheet for appearance (real, per-soul), and the soul
            # sheet carries the personality. Also lets repair_canned_sheets
            # recognise nothing needs undoing here.
            char.personality_description = ""
            char.physical_description = ""
            char.clothing = "Historically appropriate common medieval attire."
            # Empty, but never at the cost of a kept entry (E10).
            char.secret = _secrets.dump(
                _secrets.preserved(getattr(char, "secret", None)))
            char.voice_profile = ""
    if stats is not None:
        stats["succeeded"] = stats.get("succeeded", 0) + len(done_ids)
        stats["failed"] = stats.get("failed", 0) + max(0, len(chunk) - len(done_ids))
    return shadows, batch_ok


# The exact strings the old enrichment-failure path branded souls with. They
# are matched literally: a real description that happens to resemble one of
# these would have to be word-for-word identical, which no LLM output is.
_CANNED_SHEETS = {
    "personality_description": (
        "Standard demeanor.",
        "A reserved commoner focusing on daily survival.",
    ),
    "physical_description": (
        "Average build.",
        "Weathered face with simple, calloused hands.",
    ),
    "secret": (
        "A private, unrecorded embarrassment.",
    ),
    "voice_profile": (
        "A clear, standard voice speaking with a measured pacing.",
    ),
}


def repair_canned_sheets(conn):
    """Clear enrichment prose branded by the old failure path. Returns the
    number of souls touched.

    A thrown LLM call used to write a canned sheet AND clear is_placeholder,
    so the soul counted as enriched and could never be re-thinned. Those souls
    are still in every world born before that fix, reading their whole inner
    life as one of four stock sentences — and the parley prompt quotes it as
    the person. Clearing is the honest repair: appearance falls back to the
    rolled physique, and the soul sheet already carries character.

    Idempotent, cheap (one scan of a column set), and safe to run every boot.
    """
    touched = set()
    for field, canned in _CANNED_SHEETS.items():
        for text in canned:
            try:
                res = conn.execute(
                    f"MATCH (c:Character) WHERE c.{field} = $t RETURN c.id",
                    {"t": text})
                ids = []
                while res.has_next():
                    ids.append(res.get_next()[0])
                if not ids:
                    continue
                for cid in ids:
                    conn.execute(
                        f"MATCH (c:Character {{id: $id}}) SET c.{field} = ''",
                        {"id": cid})
                    touched.add(cid)
            except Exception as ex:
                print(f"[doctor] canned-sheet scan failed on {field}: {ex}")
    return len(touched)


def _completion_json(message):
    """Parse an enrichment completion, reasoning-server-proof. Under the
    SHARED game llama (started without --reasoning off) Gemma decodes into
    reasoning_content and leaves content EMPTY — the highcliff-470d7a
    lesson: nineteen souls of identical 'Average build.'. Read content
    first, fall back to the reasoning channel, and trim to the outermost
    JSON object if the model chattered around it."""
    raw = (message.content or "").strip()
    if not raw:
        raw = (getattr(message, "reasoning_content", "") or "").strip()
    if raw and not raw.startswith("{"):
        s, e = raw.find("{"), raw.rfind("}")
        if s != -1 and e > s:
            raw = raw[s:e + 1]
    return json.loads(raw)


def _llm_slot_count(default=1):
    """How many enrichment batches can decode concurrently = the llama
    server's slot count. Capped at 2: more slots shrink per-slot context
    (16384 total / np) below what prompt + 3000-token completions need."""
    try:
        import llm_util
        with llm_util.local_httpx_client(timeout=3.0) as _hc:
            r = _hc.get("http://127.0.0.1:8080/props")
        return max(1, min(2, int(r.json().get("total_slots", default))))
    except Exception:
        return default


def _twin_anchor_of_char(char):
    """The anchor id an identical twin's sheet names (physique.twin_anchor_of),
    else None — a fraternal twin and every other soul."""
    from db.physique import get_physique, twin_anchor_of
    return twin_anchor_of(get_physique(getattr(char, "physique", "") or ""))


def _twin_aware_batches(character_list, batch_size):
    """Chunk a group for enrichment, keeping TWINS in the SAME chunk.

    They no longer share one REQUEST — a soul is written whole in a call of its
    own now — but they still share one TASK, which `_enrich_batch` walks in
    sequence so the first twin's finished appearance can be handed to the
    second as canon. Twin clusters ride as their own chunk; everyone else
    chunks as before (at batch_size 1, one soul to a chunk)."""
    by_id = {e["char"].id: e for e in character_list}
    placed = set()
    batches, singles = [], []
    for entry in character_list:
        ch = entry["char"]
        if ch.id in placed:
            continue
        partners = [by_id[i] for i in (getattr(ch, "twin_ids", None) or [])
                    if i in by_id and i not in placed and i != ch.id]
        if partners:
            cluster = [entry] + partners
            # An identical twin's anchor is written first, so its finished
            # description is there to hand on (stable: nothing else moves).
            cluster.sort(key=lambda e: _twin_anchor_of_char(e["char"]) is not None)
            placed.update(e["char"].id for e in cluster)
            batches.append(cluster)
            print("      * enriching twins in sequence: "
                  + " + ".join(e["char"].name for e in cluster))
        else:
            placed.add(ch.id)
            singles.append(entry)
    for i in range(0, len(singles), batch_size):
        batches.append(singles[i:i + batch_size])
    return batches


def enrich_groups_concurrent(client, groups, relationships_map, progress,
                             span=(12, 32), batch_size=1, max_workers=2):
    """
    All groups' characters (children + adults, each with their own prompts)
    flattened into ONE queue of batch tasks on a thread pool sized to the
    llama slots — the GPU decodes the streams concurrently, roughly 1.6-1.8x
    the old sequential loop's throughput. Each chunk's characters are
    disjoint and relationships_map is read-only, so workers never contend;
    shadow refs come back as per-future return values collected in
    SUBMISSION order, keeping downstream shadow instantiation (and its
    global-RNG draws) in the sequential path's order.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    tasks = []
    for group_idx, group in enumerate(groups):
        # (chars, batch_system, individual_system[, whole_rules, is_child])
        character_list, system_prompt, individual_system = group[:3]
        whole_rules = group[3] if len(group) > 3 else None
        is_child = bool(group[4]) if len(group) > 4 else False
        for chunk in _twin_aware_batches(character_list, batch_size):
            tasks.append((group_idx, chunk, system_prompt, individual_system,
                          whole_rules, is_child))
    if not tasks:
        return []

    # SOULS, NOT BATCHES. One call is one soul now (a twin cluster is walked in
    # sequence inside its task), so the forge line counts people.
    total = sum(len(t[1]) for t in tasks)
    lo, hi = span
    state_lock = threading.Lock()
    completed = 0
    succeeded = 0
    failed = 0
    # Per-group batch-schema health: after 2 consecutive dead batch calls
    # in a group, its remaining chunks skip the doomed call entirely.
    batch_failures = {}

    def _run(group_idx, chunk, sp, isp, whole_rules, is_child):
        nonlocal completed, succeeded, failed
        with state_lock:
            skip = batch_failures.get(group_idx, 0) >= 2
        chunk_stats = {"succeeded": 0, "failed": 0}
        shadows, batch_ok = _enrich_batch(
            client, chunk, sp, isp, relationships_map, skip_batch=skip,
            whole_rules=whole_rules, is_child=is_child, stats=chunk_stats)
        with state_lock:
            if not skip:
                batch_failures[group_idx] = 0 if batch_ok else batch_failures.get(group_idx, 0) + 1
            completed += len(chunk)
            succeeded += chunk_stats["succeeded"]
            failed += chunk_stats["failed"]
            if failed:
                msg = f"Enriching souls — {succeeded}/{total} enriched ({failed} failed)"
            else:
                msg = f"Enriching souls — {completed}/{total}"
            progress.report("enrich", lo + (hi - lo) * completed / total, msg)
        return shadows

    shadows = []
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as ex:
        futures = [ex.submit(_run, gi, chunk, sp, isp, wr, ic)
                   for gi, chunk, sp, isp, wr, ic in tasks]
        for f in as_completed(futures):
            pass  # progress is reported inside _run as each batch lands
        for f in futures:  # submission order — deterministic shadow ordering
            shadows.extend(f.result())
    if failed:
        print(f"[enrich] WARNING: {failed}/{total} soul(s) fell back to defaults (LLM enrichment failed).")
        final_msg = (f"Enrichment failed — 0/{total} enriched ({failed} fell back)"
                     if succeeded == 0 else
                     f"Enriched {succeeded}/{total} souls ({failed} fell back)")
        progress.report("enrich", hi, final_msg)
    return shadows


def build_world(realm, params, progress, river_course_rule=None):
    """
    The CPU half of genesis: the procedural map, terrain rasters, the full
    title hierarchy (with per-tier anchor placement), and every POI — keeps,
    towns, villages, roads. It touches realm.titles (anchor capital binding)
    but never the characters, so run_pipeline runs it in a worker thread
    WHILE the GPU enriches souls; the two lanes meet again at injection.
    Progress from this lane stays within the 12-70 window the enrichment
    lane also reports into — the reporter keeps the bar monotonic.
    river_course_rule (PLAN_RIVERS_I): None = settlement_setting.RIVER_COURSE_RULE,
    captured ONCE here, handed to every forge stage and returned with the world
    (written to GameState.river_course_rule at birth).
    """
    from db.settlement_setting import RIVER_COURSE_RULE
    river_course_rule = int(RIVER_COURSE_RULE if river_course_rule is None else river_course_rule)
    print("Generating Procedural Map...")
    progress.report("map", 5, "Raising the mountains and carving the rivers")
    mg = MapGenerator(width=params.map.width, height=params.map.height,
                      num_counties=params.map.num_counties,
                      num_duchies=params.map.num_duchies,
                      num_kingdoms=params.map.num_kingdoms,
                      seed=params.seed, river_course_rule=river_course_rule)
    map_nodes, map_edges = mg.generate()
    if river_course_rule >= 2:
        _raw_uls = getattr(mg, "upland_lake_sites", None)
        if isinstance(_raw_uls, str):
            upland_lake_sites_json = _raw_uls if _raw_uls else "[]"
        else:
            upland_lake_sites_json = json.dumps(list(_raw_uls) if _raw_uls else [])
    else:
        upland_lake_sites_json = ""

    progress.report("terrain", 6, "Painting the overworld")
    from db.export_terrain import export_terrain_data
    # The heightfield (heightmap.bin's array) is handed to the POI pass below:
    # the castles, towns and villages are sited on it and every place's
    # setting is read off it (settlement-setting epic).
    heightfield = export_terrain_data(mg, map_nodes, river_course_rule=river_course_rule)

    # ---------------- TITLE GENERATION ----------------
    print("Generating Complete Title Hierarchy...")
    progress.report("titles", 7, "Drawing the borders of power")
    kingdoms = [n for n in map_nodes if n["type"] == "Kingdom"]
    duchies = [n for n in map_nodes if n["type"] == "Duchy"]
    counties = [n for n in map_nodes if n["type"] == "County"]

    def _counties_of(container_id):
        member_ids = {e["to"] for e in map_edges if e["type"] == "CONTAINS" and e["from"] == container_id}
        return [n for n in counties if n["id"] in member_ids]

    def _duchies_of(kingdom_id):
        member_ids = {e["to"] for e in map_edges if e["type"] == "CONTAINS" and e["from"] == kingdom_id}
        return [n for n in duchies if n["id"] in member_ids]

    all_titles = []
    kingdom_capitals = {}
    duchies_capitals = {}
    ruler_tier = params.player.ruler_tier

    # Anchor placement per ruler tier. Downstream invariant: player_county is
    # always a real county with a Fortification (active_counties below).
    if ruler_tier == "Count":
        # Today's shape: player is a count inside the liege's duchy.
        liege_capital = duchies[0]
        d_counties = _counties_of(liege_capital["id"])
        liege_county = d_counties[0] if d_counties else counties[0]
        player_county = next((n for n in d_counties if n["id"] != liege_county["id"]), counties[1])
        duchies_capitals[liege_capital["id"]] = liege_county["id"]
        existing_capitals = {
            liege_capital["id"]: "title_liege",
            player_county["id"]: "title_player",
        }
    elif ruler_tier == "Duke":
        # Player rules duchies[0]-of-kingdom; the liege King's seat is in a
        # different duchy of the same kingdom when one exists.
        kingdom = kingdoms[0]
        k_duchies = _duchies_of(kingdom["id"]) or duchies
        player_duchy = k_duchies[0]
        pd_counties = _counties_of(player_duchy["id"])
        player_county = pd_counties[0] if pd_counties else counties[0]
        king_duchy = k_duchies[1] if len(k_duchies) > 1 else k_duchies[0]
        kd_counties = _counties_of(king_duchy["id"])
        liege_county = next((n for n in kd_counties if n["id"] != player_county["id"]),
                            next((n for n in counties if n["id"] != player_county["id"]), counties[0]))
        kingdom_capitals[kingdom["id"]] = king_duchy["id"]
        duchies_capitals[player_duchy["id"]] = player_county["id"]
        duchies_capitals[king_duchy["id"]] = liege_county["id"]
        existing_capitals = {
            kingdom["id"]: "title_liege",
            player_duchy["id"]: "title_player_realm",
            player_county["id"]: "title_player",
        }
    else:  # King
        kingdom = kingdoms[0]
        k_duchies = _duchies_of(kingdom["id"]) or duchies
        player_duchy = k_duchies[0]
        pd_counties = _counties_of(player_duchy["id"])
        player_county = pd_counties[0] if pd_counties else counties[0]
        liege_county = None
        kingdom_capitals[kingdom["id"]] = player_duchy["id"]
        duchies_capitals[player_duchy["id"]] = player_county["id"]
        existing_capitals = {
            kingdom["id"]: "title_player_realm",
            player_county["id"]: "title_player",
        }

    # The chosen capital name belongs to the GEOGRAPHY too, not just the
    # title: rename the seat county before the POI pass derives keep, town
    # and village names from it — so "Greyrock" yields Greyrock Keep and
    # Greyrock Town rather than a stranger's name over the player's own gate.
    _cap_name = (params.player.capital_name or "").strip()
    if _cap_name:
        # The registry (db/place_names.py) keeps every place name unique: the
        # chosen name wins, and any other county, duchy, kingdom, sea, lake or
        # mountain that already bore it is issued a fresh one.
        mg.names.adopt(map_nodes, player_county, _cap_name)

    for k in kingdoms:
        k_duchies = [e["to"] for e in map_edges if e["type"] == "CONTAINS" and e["from"] == k["id"]]
        if k_duchies:
            kingdom_capitals.setdefault(k["id"], random.choice(k_duchies))

        if k["id"] in existing_capitals:
            for t in realm.titles:
                if t["id"] == existing_capitals[k["id"]]:
                    t["capital_id"] = k["id"]
                    # The liege's realm is the map's kingdom and bears its
                    # name (it was a fixed "Kingdom of Valerius" in every
                    # world). The player's own realm keeps the chosen name.
                    if t["id"] == "title_liege":
                        t["name"] = k["name"] if k["name"].startswith("Kingdom of ") else f"Kingdom of {k['name']}"
                    all_titles.append(t)
            continue

        tid = f"title_{k['id']}"
        all_titles.append({
            # the kingdom's location node already reads "Kingdom of X" (it was
            # "Kingdom of Kingdom of X" here); the readers that strip the
            # prefix strip it once
            "id": tid, "name": k["name"] if k["name"].startswith("Kingdom of ") else f"Kingdom of {k['name']}",
            "tier": "King",
            "gold": random.randint(1000, 5000), "military": random.randint(5000, 20000),
            "succession_law": "Primogeniture", "capital_id": k["id"]
        })

    for d in duchies:
        d_counties = [e["to"] for e in map_edges if e["type"] == "CONTAINS" and e["from"] == d["id"]]
        if d_counties:
            # Anchor seats (liege's home county, player's capital) were
            # pre-seeded in the tier block above and win over the random pick.
            duchies_capitals.setdefault(d["id"], random.choice(d_counties))

        if d["id"] in existing_capitals:
            for t in realm.titles:
                if t["id"] == existing_capitals[d["id"]]:
                    t["capital_id"] = d["id"]
                    t["gold"] *= 2
                    if t["id"] == "title_liege":
                        # The count's liege holds the map's duchy: its name
                        # (not a fixed "Duchy of Valerius") and its place in
                        # the kingdom that contains it. The anchor was minted
                        # with no liege and the title-edge pass skips anchors,
                        # so without this the duke answered to no king.
                        t["name"] = f"Duchy of {d['name']}"
                        if not t.get("de_jure_liege_id"):
                            parent_k = next((e["from"] for e in map_edges if e["type"] == "CONTAINS" and e["to"] == d["id"]), None)
                            k_title = next((kt["id"] for kt in all_titles if kt.get("capital_id") == parent_k and kt["tier"] == "King"), None)
                            if k_title:
                                t["de_jure_liege_id"] = k_title
                                t["de_facto_liege_id"] = k_title
                    all_titles.append(t)
        else:
            tid = f"title_{d['id']}"
            all_titles.append({
                "id": tid, "name": f"Duchy of {d['name']}", "tier": "Duke",
                "gold": finance_model.stream_roll(random, "duchy", finance_model.SEED_TITLE_DUCHY), "military": random.randint(1000, 4000),
                "succession_law": "Primogeniture", "capital_id": d["id"]
            })

    for c in counties:
        mult = 1.0
        c["is_duchy_capital"] = False
        c["is_kingdom_capital"] = False

        if c["id"] in duchies_capitals.values():
            mult *= 2.0
            c["is_duchy_capital"] = True
            parent_d = next((e["from"] for e in map_edges if e["type"] == "CONTAINS" and e["to"] == c["id"]), None)
            if parent_d in kingdom_capitals.values():
                mult *= 3.0
                c["is_kingdom_capital"] = True

        c["wealth_mult"] = mult

        military = 0
        if c["id"] in existing_capitals:
            for t in realm.titles:
                if t["id"] == existing_capitals[c["id"]]:
                    t["capital_id"] = c["id"]
                    t["gold"] = int(t["gold"] * mult)
                    all_titles.append(t)
                    military = int(t.get("military") or t.get("military_strength") or 0)
        else:
            tid = f"title_{c['id']}"
            military = int(random.randint(200, 800) * mult)
            # the old roll is still drawn (and discarded) so the generator's random stream - and every
            # family forged after it - stays exactly as before (the D9 golden probes pin it)
            random.randint(*finance_model.LEGACY_RNG_RANGES["county"])
            all_titles.append({
                "id": tid, "name": f"County of {c['name']}", "tier": "Count",
                # scarcity v2.4: the keyed roll (a few old-money houses at x3); the seed debts
                # are written by world_reseed / arise in play, not at generation
                "gold": finance_model.seed_gold_roll(tid, "Count", mult)[0], "military": military,
                "succession_law": "Primogeniture", "capital_id": c["id"]
            })

        # The county's lawlessness — corruption is a rolled placeholder for
        # now (a governance mechanic can replace it later); banditry weighs
        # wealth against the county levy. Travel road-event odds read this,
        # and the 'issue' flavour is grounded in it rather than pure dice.
        corruption = random.randint(5, 60)
        banditry = _banditry_level(mult, military, corruption)
        c["blob"] = {
            "wealth_mult": round(mult, 2),
            "corruption": corruption,
            "banditry": banditry,
            "issue": _generate_county_issue(
                mult, c["is_duchy_capital"] or c["is_kingdom_capital"], banditry,
                lord_seat=(c["id"] == player_county["id"]), county_id=c["id"]),
        }

    # Snap Title Nodes to Capital Coordinates
    for d_id, c_id in duchies_capitals.items():
        c_node = next(n for n in map_nodes if n["id"] == c_id)
        d_node = next(n for n in map_nodes if n["id"] == d_id)
        d_node["x"] = c_node["x"]
        d_node["y"] = c_node["y"]

    for k_id, d_id in kingdom_capitals.items():
        c_id = duchies_capitals.get(d_id)
        if c_id:
            c_node = next(n for n in map_nodes if n["id"] == c_id)
            k_node = next(n for n in map_nodes if n["id"] == k_id)
            k_node["x"] = c_node["x"]
            k_node["y"] = c_node["y"]

    # ---------------- POI GENERATION ----------------
    print("Generating Micro Locations (POIs)...")
    progress.report("pois", 8, "Founding towns, castles and villages")
    from db.poi_generator import POIGenerator
    # Only the PLAYER's county materializes eagerly (it costs ~15-45s of
    # layouts, interiors and rasters). The liege's castle rides the same
    # on-demand path as every other fort: his household staffs the bare
    # Fortification node at boot (household_generator._insert_member needs
    # no Structure), and ensure_poi_structures builds the keep on first
    # approach — verified against the boot castle passes, which skip
    # unmaterialized forts.
    active_counties = {player_county["id"]}

    def _poi_progress(message, frac):
        progress.report("pois", 8 + 4 * frac, message)

    pg = POIGenerator(map_nodes, map_edges, active_counties=active_counties,
                      progress_cb=_poi_progress, heightfield=heightfield,
                      river_course_rule=river_course_rule, save_layouts=True)
    poi_nodes, poi_edges = pg.generate()

    map_nodes.extend(poi_nodes)
    map_edges.extend(poi_edges)
    # river_course_rule / upland_lake_sites go to GameState at birth ('' under rule 1;
    # JSON array string under rule >= 2 — never NULL).
    return {"map_nodes": map_nodes, "map_edges": map_edges, "all_titles": all_titles,
            "river_course_rule": river_course_rule, "upland_lake_sites": upland_lake_sites_json}


# Curated county "troubles" — a real problem the lord (and everyone who lives
# there) knows about. Grounded in the county's wealth, picked at generation and
# stored on the county's blob so the intro chronicle and NPC dialogue can both
# surface it. Some counties are simply quiet.
_COUNTY_ISSUES_POOR = [
    "the harvests have come in thin these last years, and the smallfolk grumble at their lord's table",
    "banditry festers on the roads, and merchants have begun to shun the market",
    "a wasting sickness passed through the villages last winter, and the fields lie short of hands",
    "the tithes fall short, and the parish priest and the reeve are ever at each other's throats",
    "an old boundary quarrel with a neighbouring county has never truly been laid to rest",
]
_COUNTY_ISSUES_RICH = [
    "its wealth draws envious eyes, and more than one neighbour covets the seat",
    "the town guilds grow proud, and press the lord for charters he is loath to grant",
    "coin flows freely here, and so do rumours — the court is a nest of quiet ambition",
    "idle noble sons brawl and gamble away their inheritance, to their fathers' despair",
]
_COUNTY_ISSUES_MID = [
    "the winter was hard, and the granaries stand lower than a careful steward would like",
    "a feud simmers between two of the leading families of the county",
    "the roads want mending and the bridges are old, and no one will pay for either",
    "a dispute over grazing rights sets village against village",
    "the garrison is under-strength, and the watch on the marches has grown slack",
]


def _banditry_level(wealth_mult, military, corruption):
    """0-100 lawlessness of a county's roads: wealth draws wolves (richer
    roads, richer pickings), the county levy thins them, corruption feeds
    them. Read by travel road-event odds; persisted on the county blob."""
    prey = 30.0 * wealth_mult
    guard = (military or 0) / 12.0
    return int(max(0, min(100, round(prey + corruption * 0.6 - guard))))


def _generate_county_issue(mult, is_capital, banditry=0, lord_seat=False,
                           county_id=None):
    """A period 'trouble' for a county, or None for a quiet one — grounded in
    wealth, and in the county's ACTUAL lawlessness: the banditry line only
    appears where the roads really are dangerous (and always does when they
    are dire), so the intro never flavours a mechanic that isn't there.

    THE LORD'S OWN SEAT IS NEVER QUIET (user, 2026-09-29: the opening page
    "is meant to have some kind of scandal or initial hook"). This line is the
    matter the first council sits on (council_session.ensure_matter) and the
    matter the chronicle's charge page names; a quiet seat opened the game on
    a council with nothing before it. The quiet roll is still drawn, so every
    later draw from the shared stream lands where it did; the seat's
    replacement pick comes from its own seeded stream."""
    bandit_line = _COUNTY_ISSUES_POOR[1]
    if banditry >= 70:
        return bandit_line  # the whole county knows what the roads are
    quiet = random.random() < 0.25
    if quiet and not lord_seat:
        return None  # a quiet, untroubled county
    if is_capital or mult >= 2.5:
        pool = _COUNTY_ISSUES_RICH + _COUNTY_ISSUES_MID
    elif mult < 1.2:
        pool = _COUNTY_ISSUES_POOR + _COUNTY_ISSUES_MID
    else:
        pool = _COUNTY_ISSUES_MID
    pool = [line for line in pool if line != bandit_line or banditry >= 45]
    if quiet:
        return random.Random(f"lord-seat-issue:{county_id}").choice(pool)
    return random.choice(pool)


_BULK_LOC_HEADER = ["id", "name", "type", "x", "y", "elevation", "local_x", "local_y",
                    "width", "height", "z_level", "polygon", "footprint", "blob",
                    "visual_buildings", "visual_roads"]
_BULK_EDGE_HEADERS = {
    "CONTAINS": ["from", "to"],
    "BORDERS": ["from", "to"],
    "PART_OF_LANDMASS": ["from", "to"],
    "HAS_RIVER": ["from", "to", "path"],
    "HAS_ROAD": ["from", "to", "travel_cost", "path"],
    "CONNECTS_TO": ["from", "to", "locked", "lock_dc", "path", "kind"],
}


def _write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, quoting=csv.QUOTE_ALL)
        w.writerow(header)
        w.writerows(rows)


def _try_bulk_copy(conn, map_nodes, map_edges):
    """
    Bulk-load the spatial tables via kuzu COPY (CSV) — ~31k per-row inserts
    become 8 COPY statements. Returns {table: True} for each table loaded;
    the caller's row loops inject whatever is missing. NEVER raises.

    Scratch-verified (scratch/test_bulk_copy.py): QUOTE_ALL + ESCAPE='"'
    round-trips the JSON columns byte-for-byte; a quoted-empty field loads
    as NULL, so the loop path's '' semantics are restored by the fix-up
    statements at the end.
    """
    copied = {}
    tmp_dir = tempfile.mkdtemp(prefix="sovereign_bulk_")
    try:
        landmass_rows, loc_rows = [], []
        for n in map_nodes:
            if n.get("type") in ("Continent", "Island"):
                landmass_rows.append([n["id"], n["name"], n["type"],
                                      float(n.get("x", 0.0)), float(n.get("y", 0.0))])
            else:
                loc_rows.append([
                    n["id"], n["name"], n["type"],
                    float(n.get("x", 0.0)), float(n.get("y", 0.0)), float(n.get("elevation", 0.0)),
                    float(n.get("local_x", 0.0)), float(n.get("local_y", 0.0)),
                    float(n.get("width", 5.0)), float(n.get("height", 5.0)), int(n.get("z_level", 0)),
                    n.get("polygon", ""), n.get("footprint", ""),
                    json.dumps(n.get("blob")) if n.get("blob") else "",
                    json.dumps(n.get("visual_buildings")) if n.get("visual_buildings") else "",
                    json.dumps(n.get("visual_roads")) if n.get("visual_roads") else "",
                ])

        edge_rows = {t: [] for t in _BULK_EDGE_HEADERS}
        for e in map_edges:
            t = e["type"]
            if t in ("CONTAINS", "BORDERS", "PART_OF_LANDMASS"):
                edge_rows[t].append([e["from"], e["to"]])
            elif t == "HAS_RIVER":
                edge_rows[t].append([e["from"], e["to"], e.get("path", "")])
            elif t == "HAS_ROAD":
                edge_rows[t].append([e["from"], e["to"], int(e.get("travel_cost", 1)), e.get("path", "")])
            elif t == "CONNECTS_TO":
                edge_rows[t].append([e["from"], e["to"],
                                     "true" if e.get("locked", False) else "false",
                                     int(e.get("lock_dc", 0)), e.get("path", ""),
                                     e.get("kind") or "normal"])

        jobs = [("LandmassNode", ["id", "name", "type", "x", "y"], landmass_rows),
                ("LocationNode", _BULK_LOC_HEADER, loc_rows)]
        jobs += [(t, _BULK_EDGE_HEADERS[t], edge_rows[t]) for t in _BULK_EDGE_HEADERS]

        for table, header, rows in jobs:
            if not rows:
                copied[table] = True  # nothing for the loop to do either
                continue
            try:
                p = os.path.join(tmp_dir, f"{table}.csv")
                _write_csv(p, header, rows)
                conn.execute(f'COPY {table} FROM "{p.replace(os.sep, "/")}" (HEADER=true, ESCAPE=\'"\')')
                copied[table] = True
                print(f"[bulk] {table}: {len(rows)} rows loaded via COPY")
            except Exception as exc:
                print(f"[bulk] {table}: COPY failed ({exc}) — row loop will inject it")
                if table in ("LandmassNode", "LocationNode"):
                    # Rel COPY binds FROM/TO against node tables; without the
                    # nodes in place, every rel COPY would fail too.
                    return copied

        # Quoted-empty CSV fields load as NULL; the loop path writes ''.
        if copied.get("LocationNode"):
            for col in ("polygon", "footprint", "blob", "visual_buildings", "visual_roads"):
                conn.execute(f"MATCH (l:LocationNode) WHERE l.{col} IS NULL SET l.{col} = ''")
        for t, col in (("HAS_RIVER", "path"), ("HAS_ROAD", "path"), ("CONNECTS_TO", "path")):
            if copied.get(t):
                conn.execute(f"MATCH ()-[e:{t}]->() WHERE e.{col} IS NULL SET e.{col} = ''")
    except Exception as exc:
        print(f"[bulk] bulk copy aborted ({exc}) — row loops will inject everything")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return copied


def _holy_altar_for_group(grp):
    """Non-Christian altar replacement matching castle_plan._furnish_fixed and interiorProps."""
    if grp == "abrahamic":
        return "Prayer Niche"
    if grp == "pagan":
        return "Altar Stone"
    if grp == "none":
        return "Table"
    return None


# THE LATIN FITTINGS a house of worship is built with when its faith is not known yet (db/religious_plan.py: the world
# forge raises a town before the county's faith is decided), turned to the faith afterwards (bug batch 11-21 P10). By
# group, and the Cathars (Christian, but no cross, no water baptism, no rood) by faith. Only these exact names: a castle
# chapel's or a hall's lectern is no business of this pass.
_HOLY_EXTRA = {
    # (Neon diff2 #9: the Latin seats and benches go too; a small Pulpit is a Lectern, never a 2.4 m Minbar)
    "abrahamic": {"Baptismal Font": "Washing Basin", "Pulpit": "Lectern", "Rood Screen": "Carved Screen",
                  "Reliquary Chest": "Chest", "Bishop's Throne": "High Seat", "Abbot's Chair": "High Seat",
                  "Choir Bench": "Bench"},
    "pagan": {"Baptismal Font": "Brazier", "Pulpit": "Idol Post", "Rood Screen": "Carved Screen",
              "Reliquary Chest": "Chest", "Bishop's Throne": "High Seat", "Abbot's Chair": "High Seat",
              "Choir Bench": "Bench"},
    "none": {"Baptismal Font": "Washbasin", "Pulpit": "Lectern", "Rood Screen": "Carved Screen",
             "Reliquary Chest": "Chest", "Bishop's Throne": "High Seat", "Abbot's Chair": "High Seat",
             "Choir Bench": "Bench"},
}
_HOLY_EXTRA_FAITH = {
    "rel_cathar": {"Altar": "Table", "High Altar": "Table", "Baptismal Font": "Washbasin",
                   "Rood Screen": "Carved Screen", "Reliquary Chest": "Chest", "Bishop's Throne": "High Seat",
                   "Choir Bench": "Bench"},
    # (Christian group, so it needs its own: the Latin pews and rood become the Orthodox bench and icon screen)
    "rel_orthodox": {"Rood Screen": "Icon Screen", "Pews Row": "Bench"},
}


def _holy_asset_target(aname, grp, faith=None):
    """Replacement name for a Christian holy fitting in faith group `grp` (and, for the few that differ inside their
    group, faith `faith`), or None to keep."""
    if not aname:
        return None
    if faith in _HOLY_EXTRA_FAITH and aname in _HOLY_EXTRA_FAITH[faith]:
        return _HOLY_EXTRA_FAITH[faith][aname]
    if grp == "christian":
        return None
    if aname in _HOLY_EXTRA.get(grp, {}):
        return _HOLY_EXTRA[grp][aname]
    if "Pews" in aname:
        return "Bench"
    if "Altar" in aname:
        target = _holy_altar_for_group(grp)
        if target and target != aname:
            return target
    return None


_HOLY_EXTRA_NAMES = sorted({n for d in (*_HOLY_EXTRA.values(), *_HOLY_EXTRA_FAITH.values()) for n in d})


def holy_fittings_rename(conn, county_id, rel_id, stmt=None, *,
                         place_id=None, structure_id=None, skip_forts=False):
    """The FURNITURE of holy houses aligned to their faith: outside Christendom every
    AssetPoint named for an altar or pews becomes its faith group's fitting
    ('Altar Stone' for pagan, 'Prayer Niche' for abrahamic, 'Table' for none;
    'Bench' for pews) — the client draws a gold crucifix on anything bare /altar/.

    Respects per-structure `blob['faith']` first (e.g. a diaspora Synagogue inside a
    Christian county), falling back to `religion.fort_faith` for Fortifications and
    `rel_id` (county faith) otherwise. Idempotent: already-aligned assets are untouched.
    Returns how many AssetPoints were renamed."""
    _rows_out = []
    if structure_id:
        _ar = conn.execute(
            "MATCH (b:LocationNode {id: $bid})-[:CONTAINS]->(rm:LocationNode)"
            "-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' "
            "AND (a.name CONTAINS 'Altar' OR a.name CONTAINS 'Pews' OR a.name IN $extra) "
            "RETURN b.id, b.blob, a.id, a.name ORDER BY a.id",
            {"bid": structure_id, "extra": _HOLY_EXTRA_NAMES})
        while _ar.has_next():
            _bid, _bblob, _aid, _aname = _ar.get_next()
            _rows_out.append((_bid, _bblob, place_id or "", "", _aid, _aname))
    elif place_id:
        _ar = conn.execute(
            "MATCH (s:LocationNode {id: $pid})-[:CONTAINS]->(b:LocationNode)"
            "-[:CONTAINS]->(rm:LocationNode)-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' "
            "AND (a.name CONTAINS 'Altar' OR a.name CONTAINS 'Pews' OR a.name IN $extra) "
            "RETURN b.id, b.blob, s.id, s.type, a.id, a.name ORDER BY a.id",
            {"pid": place_id, "extra": _HOLY_EXTRA_NAMES})
        while _ar.has_next():
            _rows_out.append(_ar.get_next())
    else:
        _ar = conn.execute(
            "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(rm:LocationNode)"
            "-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' "
            "AND (a.name CONTAINS 'Altar' OR a.name CONTAINS 'Pews' OR a.name IN $extra) "
            "RETURN b.id, b.blob, s.id, s.type, a.id, a.name ORDER BY a.id",
            {"cid": county_id, "extra": _HOLY_EXTRA_NAMES})
        while _ar.has_next():
            _rows_out.append(_ar.get_next())
    if not _rows_out:
        return 0

    _struct_faith = {}
    _fort_faith = {}
    _fallback_rel = rel_id
    _fix = []
    for _bid, _bblob, _sid, _stype, _aid, _aname in _rows_out:
        if skip_forts and _stype == "Fortification":
            continue
        if _bid not in _struct_faith:
            _bf = None
            if _bblob:
                try:
                    _parsed = json.loads(_bblob) if isinstance(_bblob, str) else _bblob
                    if isinstance(_parsed, dict):
                        _bf = _parsed.get("faith") or None
                except (TypeError, ValueError):
                    _bf = None
            _struct_faith[_bid] = _bf
        _eff = _struct_faith[_bid]
        if not _eff and _stype == "Fortification" and _sid:
            if _sid not in _fort_faith:
                try:
                    from db import religion as _religion_hf
                    _fort_faith[_sid] = _religion_hf.fort_faith(conn, _sid)
                except Exception:
                    _fort_faith[_sid] = _fallback_rel
            _eff = _fort_faith[_sid]
        if not _eff:
            if not _fallback_rel:
                try:
                    from db import religion as _religion_hf
                    _fallback_rel = _religion_hf.county_faith(conn, _sid or _bid)
                except Exception:
                    _fallback_rel = "rel_catholic"
            _eff = _fallback_rel
        _grp = religion_catalog.get(_eff).get("group", "christian") if _eff else "christian"
        _target = _holy_asset_target(_aname, _grp, _eff)
        if _target:
            _fix.append((_aid, _target))
    if not _fix:
        return 0
    if stmt is None:
        stmt = conn.prepare("MATCH (l:LocationNode {id: $id}) SET l.name = $name")
    for _aid, _aname2 in _fix:
        conn.execute(stmt, {"id": _aid, "name": _aname2})
    return len(_fix)


def holy_house_rename(rel_id, subcategory, name, blob):
    """The name a forged holy house takes in a county of faith `rel_id` (insert_into_db's
    THE LAND'S HOLY HOUSES TAKE THE LAND'S FAITH), or None to leave it as it is.

    A HOUSE OF ITS OWN FAITH keeps its name (town-layout fix round L5): the Jewish quarter's
    Synagogue rides the Chapel subcategory with `faith_override`, and the forge writes that faith
    on its blob (`faith`). It is not the county's house: renamed by the county's faith it became
    that faith's chapel (and lost its name in an Orthodox county), which the lazy raise
    (generate_on_demand._materialize_structures) never did. A v1 world's forge wrote no `faith`
    on any blob, so its houses are renamed exactly as before."""
    if isinstance(blob, dict) and blob.get("faith"):
        return None
    if not subcategory:
        return None
    new = religion_catalog.building_name(rel_id, subcategory)
    # building_name returns the subcategory itself when a faith has
    # no such house (atheism's table is empty, by design) — leave
    # those alone rather than renaming a Monastery to "Monastery".
    if new and new != subcategory and new != name:
        # A dedicated house ("St. Jude's Chapel") keeps its saint's
        # name only if the faith still has saints; otherwise the
        # whole name goes, dedication and all.
        return new
    return None


def insert_into_db(realm, client=None, params=None, progress=None, world=None):
    if params is None:
        params = world_params.WorldGenParams.defaults()
    if progress is None:
        from db.gen_progress import NullReporter
        progress = NullReporter()

    db_path = world_paths.db_file()
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    import glob
    for f in glob.glob(db_path + "*"):
        try:
            if os.path.isdir(f):
                shutil.rmtree(f, ignore_errors=True)
            else:
                os.remove(f)
        except Exception as e:
            print(f"Error removing {f}: {e}")

    init_schema(db_path)

    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)

    # World geometry: prebuilt by run_pipeline's worker thread (concurrent
    # with the GPU enrichment pass), or built here for direct callers.
    if world is None:
        world = build_world(realm, params, progress)
    map_nodes = world["map_nodes"]
    map_edges = world["map_edges"]
    all_titles = world["all_titles"]

    # THE OPENING HOOK'S LINE goes into the lord's own county blob here, in the
    # nodes about to be inserted (db/opening_hook.py): the one field the first
    # council, the chronicle and every NPC's county talk read. No hook, no edit.
    try:
        from db import opening_hook as _oh_blob
        _oh_blob.stamp_county(realm, map_nodes, START_DATE)
    except Exception as _ohb:
        print(f"[opening] county blob not stamped: {_ohb}")

    progress.report("inject", 33, "Setting every stone in its place")

    # THE PAINTER STARTS WAKING NOW. Enrichment is finished (run_pipeline only
    # reaches here once both lanes have joined), so the ~20 s of ComfyUI boot —
    # python, torch, the node scan, none of which touches the card — can run
    # against everything below: injection, households, the oath and bond edges,
    # the memories, the chronicle. It used to run AFTER all of that, in dead
    # air, while the bar sat frozen. llama stays up throughout and keeps the
    # GPU; what coexists with it is a CUDA context, not a second model.
    if getattr(params, "portraits", True):
        try:
            import portrait_engine
            portrait_engine.prewarm()
        except Exception as _warm_exc:
            print(f"[portraits] prewarm not started: {_warm_exc}")

    # Bulk-load the big spatial tables while they are provably empty. COPY
    # runs as its own transaction, so it happens BEFORE the explicit one
    # below; any table it can't load falls back to the row loops.
    copied = {}
    if os.environ.get("SOVEREIGN_BULK_COPY", "1") != "0":
        copied = _try_bulk_copy(conn, map_nodes, map_edges)

    conn.execute("BEGIN TRANSACTION")

    print("Injecting GameState...")
    # 14:00, not the 08:00 breakfast crush: mid-afternoon the family keeps the
    # solar, the household is at its posts and the streets are alive — a far
    # better first sight of the world than sixty souls packed into one hall.
    # matters_state starts with told_seeded: a world forged NOW was born under
    # the told-before-tried rule, so daily_word.seed_told (a one-off migration
    # for saves made before it) must never run here. Left unset, the first
    # pulse "seeded" every open case as already told: on 10-30 a tutorial
    # world advanced 88 days with no pulse (a probe) dumped 42 cases onto the
    # new lord's docket at once.
    _rcr_val = world.get("river_course_rule")
    _rcr = 1 if _rcr_val is None else int(_rcr_val)
    _uls_val = world.get("upland_lake_sites")
    if _uls_val is None or _uls_val == "":
        _uls = "[]" if _rcr >= 2 else ""   # rule 2 always records its basins, even none
    elif isinstance(_uls_val, str):
        _uls = _uls_val
    else:
        _uls = json.dumps(_uls_val)
    conn.execute("CREATE (g:GameState {id: 'global_state', current_date: $date, current_time: 840, current_mode: 'solo', world_name: $wname, country_style: $style, span_state: '', weather_state: '', matters_state: $ms, river_course_rule: $rcr, upland_lake_sites: $uls})",
                 {"date": START_DATE, "wname": params.world_name, "style": params.player.country_style,
                  "ms": json.dumps({"told_seeded": 1}),
                  # (PLAN_RIVERS_I) the rule this world's rivers were forged under, and its upland-lake
                  # sites ('' under rule 1; JSON array string under rule >= 2) - both written explicitly, never NULL.
                  "rcr": _rcr,
                  "uls": _uls})

    # Painted faces, or the initials circle: the wizard's choice, and a property
    # of the WORLD (a world forged without them has no portraits dir at all).
    # The in-game Settings toggle is the machine-wide half; both must be on.
    try:
        conn.execute("ALTER TABLE GameState ADD portraits BOOLEAN DEFAULT true")
    except Exception:
        pass
    conn.execute("MATCH (g:GameState) SET g.portraits = $p",
                 {"p": bool(getattr(params, "portraits", True))})
    # Kin married off at the start (the noble matches doctor, BIRTH band):
    # the wizard's choice, read by generate_rulers.ensure_noble_matches when
    # the forge runs the birth doctors a few phases below. Same shape as the
    # portraits flag — a property of the WORLD, decided once.
    try:
        conn.execute("ALTER TABLE GameState ADD kin_marriages BOOLEAN DEFAULT true")
    except Exception:
        pass
    conn.execute("MATCH (g:GameState) SET g.kin_marriages = $k",
                 {"k": bool(getattr(params, "kin_marriages", True))})

    print("Injecting Religions...")
    for rel in realm.religions:
        conn.execute("CREATE (r:ReligionNode {id: $id, name: $name, clergy_gender_restriction: $rest, chaplain_title: $chap, fervor: $fervor})",
                     {"id": rel["id"], "name": rel["name"], "rest": rel["clergy_gender_restriction"], "chap": rel["chaplain_title"], "fervor": rel["fervor"]})

    print("Injecting Locations & Landmasses...")
    stmt_landmass = conn.prepare("CREATE (l:LandmassNode {id: $id, name: $name, type: $type, x: $x, y: $y})")
    stmt_location = conn.prepare("CREATE (l:LocationNode {id: $id, name: $name, type: $type, x: $x, y: $y, elevation: $e, local_x: $lx, local_y: $ly, width: $w, height: $h, z_level: $z, polygon: $poly, footprint: $fp, blob: $blob, visual_buildings: $bldgs, visual_roads: $roads})")

    for n in map_nodes:
        if n.get("type") in ["Continent", "Island"]:
            if not copied.get("LandmassNode"):
                conn.execute(stmt_landmass, {"id": n["id"], "name": n["name"], "type": n["type"], "x": float(n.get("x", 0.0)), "y": float(n.get("y", 0.0))})
        elif not copied.get("LocationNode"):
            conn.execute(stmt_location, {"id": n["id"], "name": n["name"], "type": n["type"], "x": float(n.get("x", 0.0)), "y": float(n.get("y", 0.0)), "e": float(n.get("elevation", 0.0)), "lx": float(n.get("local_x", 0.0)), "ly": float(n.get("local_y", 0.0)), "w": float(n.get("width", 5.0)), "h": float(n.get("height", 5.0)), "z": int(n.get("z_level", 0)), "poly": n.get("polygon", ""), "fp": n.get("footprint", ""), "blob": json.dumps(n.get("blob")) if n.get("blob") else "", "bldgs": json.dumps(n.get("visual_buildings")) if n.get("visual_buildings") else "", "roads": json.dumps(n.get("visual_roads")) if n.get("visual_roads") else ""})

    print("Injecting Spatial Edges...")
    stmt_contains = conn.prepare("MATCH (a:LocationNode {id: $fid}), (b:LocationNode {id: $tid}) CREATE (a)-[:CONTAINS]->(b)")
    stmt_has_river = conn.prepare("MATCH (a:LocationNode {id: $fid}), (b:LocationNode {id: $tid}) CREATE (a)-[:HAS_RIVER {path: $path}]->(b)")
    stmt_borders = conn.prepare("MATCH (a:LocationNode {id: $fid}), (b:LocationNode {id: $tid}) CREATE (a)-[:BORDERS]->(b)")
    stmt_part_of = conn.prepare("MATCH (a:LocationNode {id: $fid}), (b:LandmassNode {id: $tid}) CREATE (a)-[:PART_OF_LANDMASS]->(b)")
    stmt_has_road = conn.prepare("MATCH (a:LocationNode {id: $fid}), (b:LocationNode {id: $tid}) CREATE (a)-[:HAS_ROAD {travel_cost: $cost, path: $path}]->(b)")
    stmt_connects_to = conn.prepare("MATCH (a:LocationNode {id: $fid}), (b:LocationNode {id: $tid}) CREATE (a)-[:CONNECTS_TO {locked: $locked, lock_dc: $dc, path: $path, kind: $kind}]->(b)")
    
    for e in map_edges:
        if copied.get(e["type"]):
            continue
        if e["type"] == "CONTAINS":
            conn.execute(stmt_contains, {"fid": e["from"], "tid": e["to"]})
        elif e["type"] == "HAS_RIVER":
            conn.execute(stmt_has_river, {"fid": e["from"], "tid": e["to"], "path": e.get("path", "")})
        elif e["type"] == "BORDERS":
            conn.execute(stmt_borders, {"fid": e["from"], "tid": e["to"]})
        elif e["type"] == "PART_OF_LANDMASS":
            conn.execute(stmt_part_of, {"fid": e["from"], "tid": e["to"]})
        elif e["type"] == "HAS_ROAD":
            conn.execute(stmt_has_road, {"fid": e["from"], "tid": e["to"], "cost": e.get("travel_cost", 1), "path": e.get("path", "")})
        elif e["type"] == "CONNECTS_TO":
            conn.execute(stmt_connects_to, {"fid": e["from"], "tid": e["to"], "locked": e.get("locked", False), "dc": e.get("lock_dc", 0), "path": e.get("path", ""), "kind": e.get("kind") or "normal"})
            
    print("Injecting Titles...")
    stmt_title = conn.prepare("""
        CREATE (t:TitleNode {
            id: $id, name: $name, tier: $tier, gold: $gold,
            military_strength: $mil, succession_law: $law, polygon: ''
        })
    """)
    stmt_title_cap = conn.prepare("MATCH (t:TitleNode {id: $tid}), (l:LocationNode {id: $lid}) CREATE (t)-[:CAPITAL_LOCATION]->(l)")
    
    for t in all_titles:
        conn.execute(stmt_title, {
            "id": t["id"], "name": t["name"], "tier": t["tier"],
            "gold": t["gold"], "mil": t["military"], "law": t["succession_law"]
        })
        conn.execute(stmt_title_cap, {"tid": t["id"], "lid": t["capital_id"]})

    # ---- Paint the faiths across the map (religion epic, M2) --------------
    # Runs BEFORE the placeholder households so county_faith resolves for
    # every hearth. Anchor titles are skipped here — they are stamped from
    # their holders in the realm.titles loop below (player choice wins).
    print("Painting the faiths across the map...")
    _liege_entry = next((e["char"] for e in realm.characters if e["role"] == "Liege"), None)
    _sovereign = _liege_entry or next(e["char"] for e in realm.characters if e["role"] == "Player")
    _anchor_ids = {t["id"] for t in realm.titles}
    _county_nodes = {t["capital_id"] for t in all_titles
                     if t["tier"] == "Count" and t.get("capital_id")}
    _player_county = next((t["capital_id"] for t in realm.titles
                           if t["id"] == "title_player" and t.get("capital_id")), None)
    _realm_seeds = {c for c in (_player_county,) if c}
    _contains = [(e["from"], e["to"]) for e in map_edges if e["type"] == "CONTAINS"]
    _player_duchy = next((frm for frm, to in _contains if to == _player_county), None)
    if _player_duchy:
        _realm_seeds |= {to for frm, to in _contains
                         if frm == _player_duchy and to in _county_nodes}
    for t in realm.titles:  # the liege's own duchy keeps the realm faith too
        if t.get("capital_id") and t["tier"] == "Duke":
            _realm_seeds |= {to for frm, to in _contains
                             if frm == t["capital_id"] and to in _county_nodes}
    _faith_map = religion_geography.paint(
        all_titles, map_edges, map_nodes,
        seed=params.seed or 0, mix=params.world_faith_mix,
        realm_faith_id=_sovereign.religion_id,
        anchor_title_ids=_anchor_ids, player_county_ids=_realm_seeds)
    # A count's liege now answers to the map's king (2026-10-18). That king
    # keeps the realm faith as a duke-start's king does (an anchor there):
    # painted by plurality he could follow another faith than the realm the
    # player chose. His kingdom's other duchies keep the faith of their land.
    for t in realm.titles:
        _lk = t.get("de_jure_liege_id")
        if t["id"] == "title_liege" and _lk and _lk not in _anchor_ids:
            _faith_map[_lk] = _sovereign.religion_id
    stmt_state_rel = conn.prepare(
        "MATCH (t:TitleNode {id: $tid}), (r:ReligionNode {id: $rid}) "
        "CREATE (t)-[:STATE_RELIGION]->(r)")
    stmt_law = conn.prepare(
        "MATCH (t:TitleNode {id: $tid}) SET t.succession_law = $law")
    _title_by_id = {t["id"]: t for t in all_titles}
    for _tid in sorted(_faith_map):
        conn.execute(stmt_state_rel, {"tid": _tid, "rid": _faith_map[_tid]})
        # the land's law follows the land's faith (religion epic M9) — both
        # the node and the builder dict, so HEIR_TO ranks match the law
        _law = religion_catalog.doctrine(_faith_map[_tid], "succession_law",
                                         "Primogeniture")
        conn.execute(stmt_law, {"tid": _tid, "law": _law})
        if _tid in _title_by_id:
            _title_by_id[_tid]["succession_law"] = _law
    # Anchor titles inherit their holder's faith HERE (not in the edge loop
    # below) so the player's own county resolves for the households pass.
    for t in realm.titles:
        _holder = next(c["char"] for c in realm.characters
                       if c["char"].id == t["holder_id"])
        conn.execute(stmt_state_rel, {"tid": t["id"], "rid": _holder.religion_id})
        _law = religion_catalog.doctrine(_holder.religion_id, "succession_law",
                                         "Agnatic-Cognatic Primogeniture")
        conn.execute(stmt_law, {"tid": t["id"], "law": _law})
        t["succession_law"] = _law
    print(f"  {len(_faith_map) + len(realm.titles)} titles received a state religion.")

    # THE LAND'S HOLY HOUSES TAKE THE LAND'S FAITH.
    #
    # SettlementCharter has always accepted a faith_id and asked
    # religion_catalog for its holy-building words — but the two world-gen call
    # sites in poi_generator never passed one, so every settlement in every
    # realm was built with the "rel_catholic" default. A Tengri world came out
    # with Parish Churches, Wayside Shrines and Monasteries in it. (The
    # on-demand path, generate_on_demand, has always got this right; it is only
    # the bulk lane that was wrong.)
    #
    # It cannot simply be passed at the call site: POI generation runs on a
    # background thread BEFORE the STATE_RELIGION edges above exist, so
    # religion.county_faith would return its Catholic fallback anyway. The
    # buildings are therefore named once the faiths are known — here, the first
    # moment in the pipeline where both the structures and the state religions
    # are on record. Same catalog, same accessor, same words the on-demand path
    # would have produced.
    try:
        _capital_of = {t["id"]: t.get("capital_id") for t in all_titles
                       if t.get("capital_id")}
        _faith_of_county = {}
        _fr = conn.execute("MATCH (t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
                           "RETURN t.id, r.id")
        while _fr.has_next():
            _tid, _rid = _fr.get_next()
            _cap = _capital_of.get(_tid)
            if _cap:
                _faith_of_county.setdefault(_cap, _rid)

        _renamed = 0
        _stmt_rename = conn.prepare(
            "MATCH (l:LocationNode {id: $id}) SET l.name = $name")
        # (db/religion.RELIGIOUS_SUBCATS, the subcategories the lazy raise gives a motif)
        _religion_subcats = {"Shrine", "Chapel", "Church", "Monastery", "Cathedral"}

        def _stamp_v2_motifs(by_town, motif):
            """A v2 town's layout slots of its county-faith houses get that faith's motif, the one
            generate_on_demand._materialize_structures writes when it raises them (v1 layouts,
            whose forge never wrote one, are left as they were)."""
            from db import generate_on_demand as _god_m
            from db import town_layout as _tl_m
            for _town, _ids in sorted(by_town.items()):
                _lay = _god_m.load_cached_layout(_town)
                if not _tl_m.is_v2_layout(_lay):
                    continue
                _hit = 0
                for _slot in _lay.get("buildings") or []:
                    if _slot.get("structure_id") in _ids and _slot.get("motif") != motif:
                        _slot["motif"] = motif
                        _hit += 1
                if _hit:
                    _god_m.save_layout(_town, _lay)
        for _county_id, _rid in sorted(_faith_of_county.items()):
            # Catholic keeps the words it already has — no work, no churn.
            if religion_catalog.resolve_id(_rid) == "rel_catholic":
                continue
            _sr = conn.execute(
                "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(s:LocationNode)"
                "-[:CONTAINS]->(b:LocationNode) "
                "WHERE b.type = 'Structure' RETURN b.id, b.name, b.blob",
                {"cid": _county_id})
            _motif_of_town = {}
            while _sr.has_next():
                _bid, _bname, _bblob = _sr.get_next()
                try:
                    _bb = json.loads(_bblob or "{}") or {}
                    _sub = _bb.get("charter_subcategory")
                except Exception:
                    _bb, _sub = {}, None
                if not _sub:
                    continue
                if isinstance(_bb, dict) and _bb.get("faith"):
                    continue      # a house of its own faith (holy_house_rename's first rule)
                if _sub in _religion_subcats and _bb.get("parent_settlement_id"):
                    # a v2 town's layout slot carries the motif the lazy raise draws from the
                    # county's faith (the forge could not know it); stamped below
                    _motif_of_town.setdefault(str(_bb["parent_settlement_id"]), set()).add(_bid)
                _new = holy_house_rename(_rid, _sub, _bname, _bb)
                if _new:
                    conn.execute(_stmt_rename, {"id": _bid, "name": _new})
                    _renamed += 1
            if _motif_of_town:
                try:
                    _stamp_v2_motifs(_motif_of_town, religion_catalog.get(_rid)["motif"])
                except Exception as _mx:
                    print(f"  [faith] v2 motif stamp skipped: {_mx}")

            # ...and the FURNITURE inside them. The client picks a mesh purely
            # by asset name, and anything matching /altar/ is drawn with a gold
            # crucifix on top — which is the cross the player found in a Tengri
            # realm. The castle chapel is dressed by faith at plan time now;
            # settlement churches, abbeys and shrines are furnished in the POI
            # lane, which runs long before any faith is known, so their assets
            # are corrected here instead. Pews are a congregation's bench and a
            # church's word.
            _renamed += holy_fittings_rename(conn, _county_id, _rid, _stmt_rename)

        if _renamed:
            print(f"  {_renamed} holy buildings and fittings renamed to their county's faith.")
    except Exception as _fx:
        print(f"  [faith] holy-building rename skipped: {_fx}")

    progress.report("inject", 35, "Recording every soul in the ledger")
    print("Injecting Characters into KuzuDB...")
    stmt_char = conn.prepare("""
        CREATE (c:Character {
            id: $id, name: $name, dob: $dob, gender: $gender, sexuality: $sex,
            health: $health, piety: $piety, stress: $stress, gold: $gold,
            military_strength: $mil, voice_profile: $voice_profile, roles: $roles,
            goals: $goals, visible_traits: $vis, hidden_traits: $hid, is_noble: $noble,
            is_placeholder: $thin, enrich_tier: $tier,
            dynasty: $dynasty, council_of: $council_of,
            physical_traits: $phys, physique: $physique, physical_description: $phys_desc,
            personality_description: $pers_desc, clothing: $clothing, secret: $secret,
            values: $values, outlook: $outlook, soul: ''
        })
    """)
    stmt_rel = conn.prepare("MATCH (c:Character {id: $cid}), (r:ReligionNode {id: $rid}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)")
    stmt_sec_rel = conn.prepare("MATCH (c:Character {id: $cid}), (r:ReligionNode {id: $rid}) CREATE (c)-[:SECRETLY_FOLLOWS]->(r)")
    
    def _db_roles(char, entry):
        # The in-memory realm role "Liege" is world-gen's own key and stays.
        # The DATABASE never carries it: whose liege he is comes from the
        # title chain (db/lieges.py), so the gen liege is written as every
        # minted ruler is (generate_rulers): ["Ruler", <his tier>].
        roles = list(char.roles or [])
        if entry.get("role") != "Liege" and "Liege" not in roles:
            return roles
        rest = [r for r in roles if r not in ("Liege", "Ruler")]
        tier = getattr(char, "title_tier", None)
        head = ["Ruler"] + ([tier] if tier and tier not in rest else [])
        return head + rest

    for entry in realm.characters:
        char = entry["char"]
        # Faith colors conscience: the catalog's per-faith virtue/sin table
        # shifts genesis piety on top of the generator's Zealous/Cynical roll.
        _piety = max(0, min(100, char.piety + religion_catalog.genesis_piety_shift(
            char.religion_id,
            list(char.visible_traits or []) + list(char.hidden_traits or []))))
        # Anyone the enrichment pass did not write goes in THIN, so the lazy
        # door will write them on approach. Default EAGER: the shadow
        # characters are minted AFTER the tier stamping and have always been
        # injected non-placeholder — re-thinning them is a separate job.
        # The whole rule lives in db/enrich_tier.py so it can be tested without
        # generating a world: not-eager souls go in thin, and so do souls the
        # pass ATTEMPTED but the model wrote no sheet for (a partial object
        # salvaged by id would otherwise be branded empty forever).
        _tier = int(getattr(char, "enrich_tier", enrich_tier.TIER_EAGER))
        _attempted = bool(getattr(char, "_enrich_attempted", False))
        _thin = enrich_tier.injected_thin(
            _tier,
            enrich_attempted=_attempted,
            is_player=entry.get("role") == "Player",
            has_prose=bool((getattr(char, "personality_description", "") or "").strip()))
        if _thin and _tier == enrich_tier.TIER_EAGER:
            _tier = enrich_tier.TIER_APPROACH
            print(f"   * {char.name} came back from the batch with no sheet — "
                  f"left thin, to be written properly on first contact")

        conn.execute(stmt_char, {
            "thin": _thin,
            "tier": _tier,
            "id": char.id, "name": char.name, "dob": char.dob, "gender": char.gender, "sex": char.sexuality,
            "health": char.health, "piety": _piety, "stress": char.stress, "gold": char.gold,
            "mil": char.military_strength, "roles": _db_roles(char, entry), "vis": char.visible_traits,
            "hid": char.hidden_traits, "noble": char.is_noble,
            "goals": getattr(char, "goals", []) or [],
            "phys": getattr(char, "physical_traits", []) or [],
            "physique": getattr(char, "physique", "") or "",
            "phys_desc": getattr(char, "physical_description", "") or "",
            "pers_desc": getattr(char, "personality_description", "") or "",
            # CLOTHES ARE VALUES: the LLM's clothing prose is no longer
            # written. The BIRTH doctor "dress" rolls every soul's worn set
            # and outfit_store.wear() derives Character.clothing from it.
            "clothing": "",
            # The column stays in the DDL but is never written: the secrets
            # go in as Deeds after the COMMIT below.
            "secret": "",
            "voice_profile": getattr(char, "voice_profile", "") or "",
            "dynasty": getattr(char, "dynasty", "") or "",
            "council_of": getattr(char, "council_of", "") or "",
            # The soul's DICE. `soul` (the LLM sheet) stays '' — it is written
            # lazily on first parley, so world-gen never pays for it.
            "values": getattr(char, "values", []) or [],
            "outlook": int(getattr(char, "outlook", 50) or 50),
        })
        conn.execute(stmt_rel, {"cid": char.id, "rid": char.religion_id})
                     
        if char.secret_religion_id:
            conn.execute(stmt_sec_rel, {"cid": char.id, "rid": char.secret_religion_id})
            
    progress.report("households", 36, "Housing the common folk")
    print("Generating and injecting placeholder households for all residential structures...")
    from db.placeholder_generator import generate_placeholder_household
    for n in map_nodes:
        if n.get("type") == "Structure":
            blob = n.get("blob", {})
            if isinstance(blob, str):
                try:
                    blob = json.loads(blob)
                except:
                    blob = {}
            if blob and blob.get("charter_category") == "Residential":
                generate_placeholder_household(conn, n["id"], START_DATE)
                          
    print("Injecting Title Edges...")
    progress.report("edges", 37, "Swearing oaths of fealty")

    # Map DE_JURE_VASSAL_OF edges for dynamically generated titles. Resolve
    # the parent through its actual title id (anchor titles like
    # "title_player_realm" aren't named "title_<node>", so the old
    # f-string lookup silently dropped their vassals' edges).
    node_to_title = {t["capital_id"]: t["id"] for t in all_titles if t.get("capital_id")}
    for t in all_titles:
        if t["id"] in ("title_player", "title_player_realm", "title_liege"):
            continue  # anchors wire their liege from realm.titles fields below
        if t["tier"] in ("Count", "Duke"):
            parent = next((e["from"] for e in map_edges if e["type"] == "CONTAINS" and e["to"] == t["capital_id"]), None)
            parent_title = node_to_title.get(parent)
            if parent_title:
                conn.execute("MATCH (c:TitleNode {id: $cid}), (d:TitleNode {id: $did}) CREATE (c)-[:DE_JURE_VASSAL_OF]->(d)", {"cid": t["id"], "did": parent_title})
                
    # Connect Characters to Titles
    for t in realm.titles: # these are the hardcoded ones that characters point to
        # Find which char holds it
        # Title Holder
        conn.execute("MATCH (c:Character {id: $cid}), (t:TitleNode {id: $tid}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                     {"cid": t["holder_id"], "tid": t["id"]})
        
        # State Religion is stamped in the faith-painting block above (it
        # must exist before the placeholder-household pass).

        # Feudal Contract
        if t.get("de_jure_liege_id"):
            conn.execute("MATCH (v:TitleNode {id: $vid}), (l:TitleNode {id: $lid}) CREATE (v)-[:DE_JURE_VASSAL_OF]->(l)",
                         {"vid": t["id"], "lid": t["de_jure_liege_id"]})
        if t.get("de_facto_liege_id"):
            conn.execute("MATCH (v:TitleNode {id: $vid}), (l:TitleNode {id: $lid}) CREATE (v)-[:DE_FACTO_VASSAL_OF]->(l)",
                         {"vid": t["id"], "lid": t["de_facto_liege_id"]})
                         
        if t.get("capital_id"):
            conn.execute("MATCH (v:TitleNode {id: $vid}), (l:LocationNode {id: $lid}) CREATE (v)-[:CAPITAL_LOCATION]->(l)",
                         {"vid": t["id"], "lid": t["capital_id"]})
            
        # Write HEIR_TO lines of succession in KuzuDB
        law = t.get("succession_law", "Agnatic-Cognatic Primogeniture")
        heirs = calculate_line_of_succession(realm, t["holder_id"], law)
        for rank, heir_id in enumerate(heirs, start=1):
            conn.execute("MATCH (c:Character {id: $cid}), (t:TitleNode {id: $tid}) CREATE (c)-[:HEIR_TO {line_of_succession: $rank}]->(t)",
                         {"cid": heir_id, "tid": t["id"], "rank": rank})
            print(f"      * Assigned Heir Rank {rank}: Character ID {heir_id} for Title {t['name']}")

    progress.report("edges", 38, "Weaving bonds of love and rivalry")
    print("Calculating and Injecting Relational Edges...")
    
    def _bind_parent_child(parent_id, child_id):
        """Write BOTH lineage edges, the way every other generator does.

        This lane used to write IS_PARENT_OF alone, and it is the lane that
        builds the PLAYER's own family — so the lord's household was the one
        family in the world missing its IS_CHILD_OF edges. Readers are split
        down the middle on which convention they ask for (main's kin line,
        extended-family walk, and the enrichment household context all lean on
        IS_CHILD_OF; the family-tree UI asks both), so the lord's siblings
        silently vanished from the dialogue prompt while his parents resolved
        fine. A sister then had one kin word in her context attached to a man —
        "father" — and duly called her brother by it. Spouses two lines below
        have always been written both ways; lineage now matches.
        """
        conn.execute("MATCH (parent:Character {id: $pid}), (child:Character {id: $cid}) "
                     "CREATE (parent)-[:IS_PARENT_OF]->(child)",
                     {"pid": parent_id, "cid": child_id})
        conn.execute("MATCH (parent:Character {id: $pid}), (child:Character {id: $cid}) "
                     "CREATE (child)-[:IS_CHILD_OF]->(parent)",
                     {"pid": parent_id, "cid": child_id})

    for entry in realm.characters:
        if entry["relation"] in ["Father", "Mother"] and entry["relative_to"]:
            _bind_parent_child(entry["char"].id, entry["relative_to"].id)
        elif entry["relation"] == "Child" and entry["relative_to"]:
            _bind_parent_child(entry["relative_to"].id, entry["char"].id)
            # THE SECOND PARENT (2026-09-02). This lane bound a gen child to
            # the ANCHOR alone, so in Earth 8 the lord's consort held ZERO
            # IS_PARENT_OF edges to his own daughter: the girl was motherless
            # in every lineage walk, dossier and prompt while her father read
            # fine. generate_family now names the bearing wife (or the
            # husband) on the child itself; twins share theirs.
            _coparent_id = getattr(entry["char"], "gen_coparent_id", None)
            if _coparent_id:
                _bind_parent_child(_coparent_id, entry["char"].id)
        elif entry["relation"] == "Sibling" and entry["relative_to"]:
            # Connect the anchor's parents (Father & Mother) to the sibling character
            anchor_char = entry["relative_to"]
            sibling_char = entry["char"]
            parents = [p["char"] for p in realm.characters if p["relative_to"] == anchor_char and p["relation"] in ["Father", "Mother"]]
            for parent_char in parents:
                _bind_parent_child(parent_char.id, sibling_char.id)
        elif entry["relation"] == "Spouse" and entry["relative_to"]:
            conn.execute("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:MARRIED_TO]->(b)",
                         {"id_a": entry["char"].id, "id_b": entry["relative_to"].id})
            conn.execute("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (b)-[:MARRIED_TO]->(a)",
                         {"id_a": entry["char"].id, "id_b": entry["relative_to"].id})
        elif entry["relation"] == "Concubine" and entry["relative_to"]:
            # concubine -> patron, one direction (religion epic M7)
            conn.execute("MATCH (k:Character {id: $id_k}), (p:Character {id: $id_p}) "
                         "CREATE (k)-[:CONCUBINE_OF {since: $d}]->(p)",
                         {"id_k": entry["char"].id, "id_p": entry["relative_to"].id,
                          "d": START_DATE})
                         
    # Connect parents as married to each other
    for anchor_char in [c["char"] for c in realm.characters if c["role"] in ["Player", "Liege"]]:
        parents = [c["char"] for c in realm.characters if c["relative_to"] == anchor_char and c["relation"] in ["Father", "Mother"]]
        if len(parents) == 2:
            conn.execute("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:MARRIED_TO]->(b)",
                         {"id_a": parents[0].id, "id_b": parents[1].id})
            conn.execute("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (b)-[:MARRIED_TO]->(a)",
                         {"id_a": parents[0].id, "id_b": parents[1].id})
                         
    # The dead form no bonds: gen-dead souls stay kin in the graph but take
    # no part in the living web of opinion, friendship or desire.
    chars = [e["char"] for e in realm.characters
             if not getattr(e["char"], "gen_dead", False)]

    # Pre-compile the heavy query statements outside the N^2 loop
    op_stmt = conn.prepare("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:OPINION_OF {score: $op}]->(b)")
    attr_stmt = conn.prepare("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:ATTRACTION_TO {score: $attr}]->(b)")
    trust_stmt = conn.prepare("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:TRUST_OF {score: $tr}]->(b)")
    fear_stmt = conn.prepare("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:FEAR_OF {score: $fr}]->(b)")
    esteem_stmt = conn.prepare("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:ESTEEM_OF {score: $es, reproach: $rp, admires: $ad, rolled: $ro}]->(b)")

    player_ids = {c["char"].id for c in realm.characters if c["role"] == "Player"}
    for char_a in chars:
        if char_a.id in player_ids:
            continue
        for char_b in chars:
            if char_a.id == char_b.id: continue

            # Read from the pre-calculated in-memory dictionaries
            op = getattr(char_a, "opinions", {}).get(char_b.id, 0)
            attr = getattr(char_a, "attractions", {}).get(char_b.id, 0)
            tr = getattr(char_a, "trusts", {}).get(char_b.id, 0)
            fr = getattr(char_a, "fears", {}).get(char_b.id, 0)
            es, rp, ad, ro = getattr(char_a, "esteems", {}).get(char_b.id, (0, False, False, ""))

            conn.execute(op_stmt, {"id_a": char_a.id, "id_b": char_b.id, "op": op})
            conn.execute(attr_stmt, {"id_a": char_a.id, "id_b": char_b.id, "attr": attr})
            conn.execute(trust_stmt, {"id_a": char_a.id, "id_b": char_b.id, "tr": tr})
            conn.execute(fear_stmt, {"id_a": char_a.id, "id_b": char_b.id, "fr": fr})
            conn.execute(esteem_stmt, {"id_a": char_a.id, "id_b": char_b.id, "es": es, "rp": rp, "ad": bool(ad), "ro": ro or ""})
            
    # ---------------- DYNAMIC RIVAL, FRIEND, AND LOVER CALCULATIONS ----------------
    print("Writing Rivals, Friends, and Lovers to KuzuDB...")

    # A BOND BETWEEN TWO STRANGERS IS NOT A BOND (2026-09-05). The matrices
    # roll a number for every pair in the realm, but HAS_MET does not exist
    # yet — the doctors mint it after the COMMIT below — so ±80 alone once
    # gave the player six rivals, two lovers and four friends he had never
    # met, and 32 of the realm's 34 rival edges joined two strangers. The
    # forge's acquaintance set (`build_gen_met`, run in run_pipeline) is the
    # gate; the pairs that DO pass are handed to `ensure_has_met` further
    # down, so a bond always implies acquaintance in the graph as well.
    #
    # A realm built without that pass at all (a probe's synthetic house) has
    # no attribute and is left ungated — the gate must never silently empty a
    # test world of every bond it was built to exercise.
    _gen_met = getattr(realm, "gen_met", None)

    def _bond_met(a_id, b_id):
        return _gen_met is None or frozenset((a_id, b_id)) in _gen_met

    _drop_lovers, _drop_rivals, _drop_friends = set(), set(), set()
    _n_lovers = _n_rivals = _n_friends = 0
    realm.gen_bond_pairs = []

    def _bonded(a_id, b_id):
        realm.gen_bond_pairs.append((a_id, b_id))
    
    # Pre-compile SQL prepared statements
    rival_stmt = conn.prepare("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:IS_RIVAL]->(b)")
    friend_stmt = conn.prepare("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:IS_FRIEND]->(b)")
    lover_stmt = conn.prepare("MATCH (a:Character {id: $id_a}), (b:Character {id: $id_b}) CREATE (a)-[:IS_LOVER]->(b)")
    
    player_id = list(player_ids)[0] if player_ids else None
    player_char = next((c["char"] for c in realm.characters if c["char"].id == player_id), None)

    # 0. THE LORD'S CIRCLE, WRITTEN FROM THE RECORD. `assign_player_bonds`
    #    chose it back in run_pipeline, before the tier pass, so the souls in
    #    it are already eager, already painted and already declared met. The
    #    writers below no longer re-derive any of it — they only ADD to it,
    #    and every one of them skips a recorded soul.
    #
    #    WHY SKIPPING MATTERS: Kuzu is a MULTIGRAPH with no uniqueness
    #    constraint, so a second CREATE for the same pair is a second edge,
    #    not an overwrite. Worse, a soul recorded as the lord's lover whose
    #    opinion also happens to clear +80 would be written IS_FRIEND on top
    #    of IS_LOVER, and every prompt in the game would name both.
    _player_bond_rec = [(c, k) for c, k, _n in
                        (getattr(realm, "player_bonds", None) or [])
                        if c != player_id]
    _player_bond_ids = {c for c, _k in _player_bond_rec}
    # A SECRET PAIR IS NEVER ALSO RIVALS (hartsvale 2026-09-29). The pair's
    # IS_LOVER is written after these passes (write_secret_pair_edges), so a
    # pair whose rolled opinions sat at -80 was written IS_RIVAL here and
    # IS_LOVER there. The secret wins: no IS_RIVAL between a pair, and none
    # of the lord's organic friend/rival edges on his own partner (a soul is
    # in exactly one of his bonds; assign_secret_partners struck any forged
    # one already).
    _secret_pair_set = {frozenset((_sa, _sb)) for _sa, _sb, *_st in
                        (getattr(realm, "secret_pairs", None) or [])}
    # The marriage years the adultery law reads in the two lover passes below
    # (forge_marriage_spans; round 5).
    _law_spans = forge_marriage_spans(realm)
    _bond_stmt_of = {"lover": lover_stmt, "rival": rival_stmt, "friend": friend_stmt}
    _chars_by_id = {c.id: c for c in chars}
    if player_id:
        for _pb_cid, _pb_kind in _player_bond_rec:
            _pb_char = _chars_by_id.get(_pb_cid)
            _pb_stmt = _bond_stmt_of.get(_pb_kind)
            if _pb_char is None or _pb_stmt is None:
                continue
            # The two gates that never move: no babe in arms, and no bond
            # between strangers.
            if is_infant(getattr(_pb_char, "age", None)):
                continue
            if not _bond_met(_pb_cid, player_id):
                continue
            conn.execute(_pb_stmt, {"id_a": _pb_cid, "id_b": player_id})
            if _pb_kind == "lover":
                _n_lovers += 1
            elif _pb_kind == "rival":
                _n_rivals += 1
            else:
                _n_friends += 1
            _bonded(_pb_cid, player_id)
            print(f"      * Edge Created: (NPC {_pb_char.name})"
                  f"-[:IS_{_pb_kind.upper()}]->(Player)")

    # 1. Gather all NPCs attracted >= 80 to the Player who are compatible with
    # the Player's sexuality. lover_half_eligible adds the hard gates: both
    # sides of age (16+) and the NPC not despising the player — attraction
    # alone once yielded lovers who hated their beloved.
    npcs_attracted_to_player = []
    for char_a in chars:
        if char_a.id == player_id:
            continue
        attr = getattr(char_a, "attractions", {}).get(player_id, 0)
        op = getattr(char_a, "opinions", {}).get(player_id, 0)
        if char_a.id in _player_bond_ids:
            continue          # already written from the record above
        if player_char and lover_half_eligible(char_a, player_char, attr, op):
            # BOTH directions of the sexuality rule, as assign_player_bonds
            # asks: one way only let a soul whose own sexuality refuses the
            # lord become his organic lover (~3% of the 80+ attractions,
            # measured 2026-09-30).
            if (is_sexuality_compatible(player_char, char_a)
                    and is_sexuality_compatible(char_a, player_char)):
                if _bond_met(char_a.id, player_id):
                    npcs_attracted_to_player.append(char_a)
                else:
                    _drop_lovers.add(tuple(sorted([char_a.id, player_id])))
            
    # Select lover(s) for the Player. The Chaste keep desire on a short leash —
    # no lovers at all; the Lustful gather two where others take one.
    player_lovers = []
    _p_traits = getattr(player_char, "visible_traits", []) if player_char else []
    is_player_chaste = "Chaste" in _p_traits
    if player_char and npcs_attracted_to_player and not is_player_chaste:
        is_player_lustful = "Lustful" in _p_traits
        limit = 2 if is_player_lustful else 1
        # THE FORCED-LOVER PRIORITY LOGIC IS GONE, and nothing is lost with
        # it: the record above has already written every lover the forge
        # chose, and this pool no longer holds any of them, so there is no
        # sample that could drop one. The Chaste/Lustful cap still governs
        # THIS pass — `assign_player_bonds` honoured the very same rule when
        # it dealt the wants, and the organic pass adds on top of them. The
        # lord's tastes gate this pass too (`_organic_player_lovers`).
        player_lovers = _organic_player_lovers(realm, npcs_attracted_to_player,
                                               limit)
        if getattr(realm, "romantic_past", "fate") == "none":
            # "NO LOVERS" (user D5): after the draw, so every later roll in
            # the forge is the roll it was; none of them is written.
            if player_lovers:
                print(f"      * {len(player_lovers)} organic lover(s) of the lord "
                      f"not written (Past loves: no lovers)")
            player_lovers = []
        # THE ADULTERY LAW, AFTER THE DRAW (round 5): the sample above drew
        # from the global stream over the list it always did; an unlawful
        # pick (either married to a third soul without both holding
        # Adulterer, or his own spouse) is simply not written, so every later
        # roll in the forge is the roll it was.
        _law_kept = [c for c in player_lovers
                     if live_pair_lawful(_law_spans, player_char, c)]
        for _c in player_lovers:
            if _c not in _law_kept:
                print(f"      * [adultery-law] no lover edge {_c.name} -> the lord: "
                      f"a marriage stands and both do not hold Adulterer")
        player_lovers = _law_kept

        for lover_npc in player_lovers:
            conn.execute(lover_stmt, {"id_a": lover_npc.id, "id_b": player_id})
            _n_lovers += 1
            _bonded(lover_npc.id, player_id)
            print(f"      * Edge Created: (NPC {lover_npc.name})-[:IS_LOVER]->(Player {player_char.name})")

    # 2. Iterate through all NPCs to compute their Rival, Friend, and NPC-to-NPC Lover edges
    processed_rivals = set()
    processed_friends = set()
    processed_lovers = set()
    _law_skipped_npc_lovers = []    # the adultery law's skips (round 5)
    realm.law_skipped_lovers = _law_skipped_npc_lovers

    # 2a. THE COURT'S OWN REACH ACROSS THE REALM, written from the record.
    #     `assign_court_bonds` chose these at |60| mutual, and the organic
    #     pass below wants ±80 — so it would never write them, and if the
    #     numbers happened to clear ±80 it would write them a SECOND time.
    #     Seeding `processed_*` with the pair is what stops that: the pass
    #     reads those sets before it creates anything.
    for _cb_a, _cb_b, _cb_kind in (getattr(realm, "court_bonds", None) or []):
        _cb_pair = tuple(sorted([_cb_a, _cb_b]))
        _cb_stmt = friend_stmt if _cb_kind == "friend" else rival_stmt
        _cb_seen = processed_friends if _cb_kind == "friend" else processed_rivals
        if _cb_pair in _cb_seen:
            continue
        if _cb_kind != "friend" and frozenset(_cb_pair) in _secret_pair_set:
            print(f"      * no court rivalry between a secret pair "
                  f"({_cb_a[:8]} <-> {_cb_b[:8]}): the secret wins")
            continue
        if _cb_a not in _chars_by_id or _cb_b not in _chars_by_id:
            continue
        if (is_infant(getattr(_chars_by_id[_cb_a], "age", None))
                or is_infant(getattr(_chars_by_id[_cb_b], "age", None))):
            continue
        if not _bond_met(_cb_a, _cb_b):
            continue
        conn.execute(_cb_stmt, {"id_a": _cb_a, "id_b": _cb_b})
        conn.execute(_cb_stmt, {"id_a": _cb_b, "id_b": _cb_a})
        _cb_seen.add(_cb_pair)
        if _cb_kind == "friend":
            _n_friends += 1
        else:
            _n_rivals += 1
        _bonded(_cb_a, _cb_b)
        print(f"      * Edges Created: (NPC {_chars_by_id[_cb_a].name}) <-> "
              f"(NPC {_chars_by_id[_cb_b].name}) as "
              f"{'FRIENDS' if _cb_kind == 'friend' else 'RIVALS'} across courts")


    # The incest law's own map, for the NPC lover pass below (the matrix
    # reads the same one in run_pipeline).
    _npc_kin_map = build_close_kin_map(realm)

    for char_a in chars:
        if char_a.id == player_id:
            continue

        # A babe in arms is bound to nobody. The opinion matrix above still
        # rolls her a number, because that is the row she wakes into when she
        # levels up at two — but a NUMBER IS NOT A BOND, and it is the bonds
        # the chronicle reads aloud. Without this an IS_RIVAL edge minted on a
        # one-year-old put "the shadow of discord" into his intro slide
        # (2026-09-04). Gated on BOTH sides: nobody is a babe's rival either.
        if is_infant(getattr(char_a, "age", None)):
            continue

        # --- RIVALS & FRIENDS ---
        for char_b in chars:
            if char_a.id == char_b.id:
                continue
            if is_infant(getattr(char_b, "age", None)):
                continue

            op_a_to_b = getattr(char_a, "opinions", {}).get(char_b.id, 0)
            
            if char_b.id == player_id:
                # NPC to Player (Single directional)
                if char_a.id in _player_bond_ids:
                    # THE RECORD ALREADY SPOKE FOR THIS SOUL. Writing again
                    # here would give the lord a duplicate edge, or a friend
                    # who is also his lover.
                    continue
                if frozenset((char_a.id, player_id)) in _secret_pair_set:
                    # HIS SECRET PARTNER: the lover edge is hers, no other.
                    continue
                if op_a_to_b <= -80:
                    if _bond_met(char_a.id, player_id):
                        conn.execute(rival_stmt, {"id_a": char_a.id, "id_b": player_id})
                        _n_rivals += 1
                        _bonded(char_a.id, player_id)
                        print(f"      * Edge Created: (NPC {char_a.name})-[:IS_RIVAL]->(Player)")
                    else:
                        _drop_rivals.add(tuple(sorted([char_a.id, player_id])))
                elif op_a_to_b >= 80:
                    if _bond_met(char_a.id, player_id):
                        conn.execute(friend_stmt, {"id_a": char_a.id, "id_b": player_id})
                        _n_friends += 1
                        _bonded(char_a.id, player_id)
                        print(f"      * Edge Created: (NPC {char_a.name})-[:IS_FRIEND]->(Player)")
                    else:
                        _drop_friends.add(tuple(sorted([char_a.id, player_id])))
            else:
                # NPC to NPC (Mutual / Bidirectional check)
                pair = tuple(sorted([char_a.id, char_b.id]))
                op_b_to_a = getattr(char_b, "opinions", {}).get(char_a.id, 0)
                
                if op_a_to_b <= -80 and op_b_to_a <= -80:
                    if frozenset(pair) in _secret_pair_set:
                        pass      # a secret pair: the lover edge wins
                    elif pair not in processed_rivals:
                        if not _bond_met(char_a.id, char_b.id):
                            _drop_rivals.add(pair)
                        else:
                            conn.execute(rival_stmt, {"id_a": char_a.id, "id_b": char_b.id})
                            conn.execute(rival_stmt, {"id_a": char_b.id, "id_b": char_a.id})
                            processed_rivals.add(pair)
                            _n_rivals += 1
                            _bonded(char_a.id, char_b.id)
                            print(f"      * Edges Created: (NPC {char_a.name}) <-> (NPC {char_b.name}) as RIVALS")

                elif op_a_to_b >= 80 and op_b_to_a >= 80:
                    if pair not in processed_friends:
                        if not _bond_met(char_a.id, char_b.id):
                            _drop_friends.add(pair)
                        else:
                            conn.execute(friend_stmt, {"id_a": char_a.id, "id_b": char_b.id})
                            conn.execute(friend_stmt, {"id_a": char_b.id, "id_b": char_a.id})
                            processed_friends.add(pair)
                            _n_friends += 1
                            _bonded(char_a.id, char_b.id)
                            print(f"      * Edges Created: (NPC {char_a.name}) <-> (NPC {char_b.name}) as FRIENDS")

        # --- NPC TO NPC LOVERS ---
        # Both of age, neither past forgiving, and drawn 80 one way and 40 the
        # other (bond_rules.npc_lover_pair_ok; user, 2026-09-30: "80 one way,
        # 40 the other"). The lord's own rule stays at 80.
        #
        # SEXUALITY BOTH WAYS AND NO CLOSE KIN, said outright. At 80/80 the
        # -80 terms inside the score kept both out by arithmetic alone; the
        # 40 side cannot — measured 2026-09-30: 11 of 424 forge couples at
        # 80/40 were a sexuality mismatch.
        eligible_npc_lovers = []
        for char_b in chars:
            if char_b.id == player_id or char_a.id == char_b.id:
                continue
            # A BASTARD DEALT FROM THE SECRET PAST (db/past_dealer) is a soul
            # minted after every draw of the forge: it takes no part in this
            # pass's shared random.sample, on either side, so the global
            # stream draws exactly what it drew before (Argon finding 3).
            if getattr(char_a, "gen_past_bastard", False) \
                    or getattr(char_b, "gen_past_bastard", False):
                continue
            if not (is_sexuality_compatible(char_a, char_b)
                    and is_sexuality_compatible(char_b, char_a)):
                continue
            if closely_related(_npc_kin_map, char_a.id, char_b.id):
                continue
            attr_a_to_b = getattr(char_a, "attractions", {}).get(char_b.id, 0)
            attr_b_to_a = getattr(char_b, "attractions", {}).get(char_a.id, 0)
            op_a_to_b = getattr(char_a, "opinions", {}).get(char_b.id, 0)
            op_b_to_a = getattr(char_b, "opinions", {}).get(char_a.id, 0)
            if npc_lover_pair_ok(char_a, char_b, attr_a_to_b, attr_b_to_a,
                                 op_a_to_b, op_b_to_a):
                if _bond_met(char_a.id, char_b.id):
                    eligible_npc_lovers.append(char_b)
                else:
                    _drop_lovers.add(tuple(sorted([char_a.id, char_b.id])))
                
        if eligible_npc_lovers:
            is_lustful = "Lustful" in getattr(char_a, "visible_traits", [])
            limit = 2 if is_lustful else 1
            selected_lovers = []
            if len(eligible_npc_lovers) > limit:
                selected_lovers = random.sample(eligible_npc_lovers, limit)
            else:
                selected_lovers = eligible_npc_lovers
                
            for lover_npc in selected_lovers:
                pair = tuple(sorted([char_a.id, lover_npc.id]))
                # THE ADULTERY LAW, AFTER THE DRAW (round 5). The candidate
                # list and the random.sample above are exactly what they
                # were, so the shared stream draws the same numbers; a pick
                # where either soul is married to a third (or the two are
                # spouses) without both holding Adulterer is not written.
                if pair not in processed_lovers and not live_pair_lawful(
                        _law_spans, char_a, lover_npc):
                    processed_lovers.add(pair)
                    _law_skipped_npc_lovers.append(pair)
                    print(f"      * [adultery-law] no lover edges {char_a.name} <-> "
                          f"{lover_npc.name}: a marriage stands and both do not "
                          f"hold Adulterer")
                    continue
                if pair not in processed_lovers:
                    conn.execute(lover_stmt, {"id_a": char_a.id, "id_b": lover_npc.id})
                    conn.execute(lover_stmt, {"id_a": lover_npc.id, "id_b": char_a.id})
                    processed_lovers.add(pair)
                    _n_lovers += 1
                    _bonded(char_a.id, lover_npc.id)
                    print(f"      * Edges Created: (NPC {char_a.name}) <-> (NPC {lover_npc.name}) as LOVERS")

        # ---------------- UNIFIED PROCEDURAL MEMORIES INJECTION ----------------
    _bond_drop_n = len(_drop_lovers) + len(_drop_rivals) + len(_drop_friends)
    print(f"   * bonds: {_n_lovers} lovers, {_n_rivals} rivals, {_n_friends} "
          f"friends written; {_bond_drop_n} candidate bonds dropped as unmet")

    progress.report("memories", 39, "Sealing first memories into every mind")
    # WORLD-GEN WRITES NO MEMORIES ANY MORE. Enrichment returns character-sheet
    # fields only; every soul's memories come from the dedicated per-soul call
    # in db/memory_gen.py — the post-boot pass and the lazy warm calls. What
    # still runs here is the shared-secret mirror, which is dealt by the dice.

    # 2b. A SECRET WITH TWO PEOPLE IN IT BELONGS TO BOTH OF THEM. The partner
    #     was chosen back in run_pipeline, before enrichment, so both souls'
    #     secrets already name each other. What is left is the GRAPH's half:
    #     the lover bond and a warm enough attraction to justify it.
    try:
        _n_shared = write_secret_pair_edges(conn, realm, player_id=player_id)
        if _n_shared:
            print(f"   * {_n_shared} two-way secret(s) bonded in the graph")
    except Exception as _ssx:
        print(f"[secrets] secret-pair edge pass skipped: {_ssx}")

    # 3. THE INTRO CAST — the player's kin and their own council. No memory is
    #    written here any more (db/memory_gen.py owns both sides of that), but
    #    the SET is still wanted: the painters and the chronicle read it, and it
    #    cannot be re-derived from HAS_MET, which does not exist at world-gen.
    #    Physicians are met in play; no gen-time portrait or intro slide (player 10-29).
    _council = _council_titles() - {"Physician", "Court Physician"}
    _player_entry = next((e for e in realm.characters if e.get("role") == "Player"), None)
    _intro_cast = []
    if _player_entry:
        _pc = _player_entry["char"]
        _intro_cast.append(_pc.id)
        for e in realm.characters:
            ch = e["char"]
            if ch.id == _pc.id:
                continue
            if getattr(ch, "gen_dead", False):
                continue  # no intro slide or painted face for the departed
            kin = e.get("relation") if e.get("relative_to") is _pc else None
            roles = getattr(ch, "roles", []) or []
            office = None
            # Only the PLAYER's own officers stand in the intro — the liege's
            # court (council_of = liege) is his business.
            if getattr(ch, "council_of", None) == _pc.id:
                office = e.get("role") if e.get("role") in _council else next(
                    (r for r in roles if r in _council), None)
            if not (kin or office):
                continue
            _intro_cast.append(ch.id)

    conn.execute("COMMIT")
    print("Database successfully built.")

    # THE SECRETS ARE DEEDS (Crimes & Punishment C1). `char.secret` is only
    # the in-memory staging the enrichment passes write into (the node above
    # was created with secret: '' — Character.secret is no longer read or
    # written by anything). Every soul now exists, so a pair's partner can be
    # named: each soul's list becomes deeds through the one door. After the
    # COMMIT: the schema is DDL (Kuzu law 4), and ensure_schema (not
    # configure) because its once-per-process flag may be spent on another
    # world's connection.
    try:
        from db import deeds as _deeds
        _deeds.ensure_schema(conn)
        _n_secret_souls = 0
        for entry in realm.characters:
            ch = entry["char"]
            _ents = _secrets.load(getattr(ch, "secret", None))
            if not _ents:
                continue
            try:
                _secrets.write(conn, ch.id, _ents)
                _n_secret_souls += 1
            except Exception as _sec_exc:
                print(f"  [secrets] {ch.name}: deeds not written: {_sec_exc}")
        print(f"  {_n_secret_souls} soul(s) keep their secrets as deeds.")
        # A BLOOD-KIN LOVER OF THE LORD'S is an incest deed too, not just a
        # dealt 'Incestuous' secret pair (write_kin_lover_deeds).
        try:
            _n_kin = write_kin_lover_deeds(conn, player_id)
            if _n_kin:
                print(f"  {_n_kin} kin lover(s) of the lord's recorded as incest deed(s).")
        except Exception as _kin_exc:
            print(f"  [secrets] the kin-lover deed pass skipped: {_kin_exc}")
    except Exception as _deed_exc:
        print(f"  [secrets] the deed store is unavailable: {_deed_exc}")

    # Souls dead before the story begins (custom-family parents who do not
    # "live"): stamp them with the death engine's OWN columns so every ALIVE
    # filter in the runtime treats them exactly like any other corpse. The
    # schema call is unconditional — idempotent, and it guarantees is_dead
    # exists for any gen-time reader (the intro chronicle filters on it
    # before the world has ever booted). It sits AFTER the big injection
    # COMMIT above: Kuzu DDL auto-commits, and running it inside the open
    # transaction killed the COMMIT ("No active transaction").
    from db import death_engine
    death_engine.ensure_schema(conn)
    # ...and the placeholder houses' buried co-parents (BF 12-02), queued while
    # the columns did not exist inside the injection transaction.
    from db import placeholder_generator as _pg_dead
    _n_pd = _pg_dead.flush_pending_deaths(conn)
    if _n_pd:
        print(f"    * {_n_pd} placeholder co-parent(s) buried before the start")
    for entry in realm.characters:
        ch = entry["char"]
        if getattr(ch, "gen_dead", False):
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.is_dead = true, "
                "c.died_on = $d, c.death_cause = $cause",
                {"id": ch.id, "d": ch.gen_died_on, "cause": ch.gen_death_cause})
            print(f"    * Dead before the start: {ch.name} ({ch.gen_death_cause}, {ch.gen_died_on})")
    # BIRTH STATUS (the wizard book, E4): a forged concubine's child
    # ('concubine_born') or the lover's child ('bastard'). The column is not
    # in the base DDL — ensure_schema above adds it (default 'legitimate') —
    # so only the souls that differ are written, after it, like the dead.
    for entry in realm.characters:
        ch = entry["char"]
        _bs = getattr(ch, "gen_birth_status", "legitimate") or "legitimate"
        if _bs != "legitimate":
            conn.execute("MATCH (c:Character {id: $id}) SET c.birth_status = $bs",
                         {"id": ch.id, "bs": _bs})
            print(f"    * Birth status {_bs}: {ch.name}")

    # Pence-native world: stamp it so the legacy redenomination audit never
    # touches it (finance epic M0). Failure is survivable — the audit's
    # heuristic classifies stampless worlds by title-gold scale.
    try:
        from db import finance_engine as _finance_engine
        _finance_engine.stamp_new_world(conn)
    except Exception as _fin_exc:
        print(f"[finance] gen-time stamp skipped: {_fin_exc}")

    # ---- THE SERVANT LOVER LIVES AT THE LORD'S SEAT -----------------------
    # A household post is served under his roof: anchored where his kin are
    # anchored (generate_rulers.home_context's `player_seat`, the seat
    # `_assign_home` gives `player_kin`), BEFORE the realm doctors — so the
    # census pass finds the soul already housed, the home doctor keeps it (a
    # catalog household role, role_key_of), and the households doctor
    # (ensure_castle_household) counts it toward its post's quota and hires
    # one head fewer. After the COMMIT above: _flush_anchors opens its own
    # transaction.
    _servant_ids = [e["char"].id for e in realm.characters
                    if getattr(e["char"], SERVANT_LOVER_FLAG, False)]
    if _servant_ids:
        try:
            from db.generate_rulers import _flush_anchors, home_context
            _sl_seat = home_context(conn).get("player_seat")
            if _sl_seat:
                _flush_anchors(conn, {cid: _sl_seat for cid in _servant_ids})
                print(f"    * {len(_servant_ids)} servant lover(s) housed at the "
                      f"lord's seat ({_sl_seat})")
            else:
                print("    * the servant lover(s) wait for the census: the lord "
                      "has no seat yet")
        except Exception as _sl_exc:
            print(f"[bonds] servant lover anchor skipped: {_sl_exc}")

    # ---- THE REALM TAKES ITS SHAPE ---------------------------------------
    # Every title ruled, every court seated, the two great households staffed,
    # and the acquaintance fabric woven between them.
    #
    # This used to happen on the world's FIRST BOOT, and it was 48 of the 52
    # seconds the player spent staring at "the world is changing hands" with a
    # full bar and nothing moving. It was never repair work — it MINTS the
    # world — so it belongs here, in the forge, where there is a bar to move.
    #
    # WHY HERE AND NOT ELSEWHERE, each reason load-bearing:
    #   * after the COMMIT above — three of these open their own transactions,
    #     and Kuzu DDL auto-commits;
    #   * after the finance stamp — it classifies the world pence-native, and
    #     these mint title-holders whose gold the redenomination audit would
    #     otherwise re-scale;
    #   * before ensure_page below — its fallback resolves the fort from the
    #     player's LOCATED_IN, which ensure_home_anchors is what creates;
    #   * before ensure_outfits — it dresses officers the painters then read;
    #   * before the chronicle — which reads the council AND the court, and
    #     until now saw a court with nobody in it (nothing had a LOCATED_IN at
    #     gen, so player_circle's home-fort filter rejected every candidate,
    #     and the "COURT (others at your seat)" block has never once appeared
    #     in any world ever forged).
    try:
        from db import world_doctors as _wd
        _wd_names = _wd.names(_wd.BIRTH)
        # 46->50, carved out of the old memories(47)->chronicle(48) gap. Without
        # a band of its own this pass would simply move the frozen screen from
        # the boot into the forge, which is no gift to anybody.
        _wd_lo, _wd_hi = 40.0, 62.0
        _wd_say = {
            "realm": "Crowning every realm and seating its court",
            "households": "The great houses take on their servants",
            "social-fabric": "Teaching every soul the faces it lives beside",
            "stars": "Marking the faces the lord already knows",
            "dress": "Dressing every soul in the realm",
        }

        # A BAND IS NOT ENOUGH ON ITS OWN. The callback below fires once per
        # DOCTOR, and `households` alone runs for ~80 seconds staffing three
        # keeps — so the first cut of this sat at 47% for eighty seconds with
        # one unchanging line, which is the very frozen screen this whole
        # exercise exists to kill, merely relocated from the boot to the forge.
        # So a heartbeat creeps the bar between doctors, and each doctor
        # boundary sets a floor it cannot fall back below. Same shape as the
        # painter's warm-up beat: asymptotic, so it can never overrun the band.
        import math as _wd_math
        _wd_floor = [_wd_lo]
        _wd_line = [_wd_say["realm"]]
        _wd_stop = threading.Event()

        def _wd_beat():
            t0 = time.time()
            while not _wd_stop.wait(2.0):
                dt = time.time() - t0
                room = _wd_hi - _wd_floor[0]
                progress.report("realm",
                                _wd_floor[0] + room * (1.0 - _wd_math.exp(-dt / 30.0)),
                                _wd_line[0])

        def _wd_progress(name, i, total):
            _wd_floor[0] = _wd_lo + (_wd_hi - _wd_lo) * i / max(1, total)
            _wd_line[0] = _wd_say.get(name, f"Settling the realm — {name}")
            progress.report("realm", _wd_floor[0], _wd_line[0])

        progress.report("realm", _wd_lo, _wd_say["realm"])
        _wd_thread = threading.Thread(target=_wd_beat, name="realm-beat",
                                      daemon=True)
        _wd_thread.start()
        _wd_failed = []
        try:
            for _dn, _ds in _wd.run(conn, _wd.BIRTH, 0, on_progress=_wd_progress,
                                    failed=_wd_failed):
                print(f"[doctor] {_dn} {_ds:.2f}s")
        finally:
            _wd_stop.set()
            _wd_thread.join(timeout=3.0)
        # Stamped CURRENT, so the world's first boot finds nothing owing and
        # runs none of them — neither these nor any migration written to date.
        # Unless a doctor FAILED: then stamped short of it, so the first boot
        # re-offers it. Stamping current regardless (until 10-13) left a world
        # whose realm doctor died at birth unhealed for ever.
        _wd_rev = _wd.stamp_revision_after(_wd_failed)
        _wd.stamp_current(conn, _wd_rev)
        print(f"[doctor] world stamped at revision {_wd_rev}"
              + (f" ({len(_wd_failed)} failed: "
                 f"{', '.join(d.name for d in _wd_failed)})" if _wd_failed else ""))
    except Exception as _wd_exc:
        # A world whose realm doctors failed here is not broken — the boot
        # still runs them, exactly as it always did. Never fail the forge.
        print(f"[doctor] gen-time realm doctors skipped: {_wd_exc}")

    # ---- THE SKIN LINE, OVER THE WHOLE GRAPH ------------------------------
    # The court was settled in memory before enrichment (harmonise_gen_skin);
    # the realm doctors above then MINTED more families — every other title's
    # ruler with consort, parents, siblings and children, the lord's siblings'
    # matches and their children, the households' kin. One whole-world pass
    # over IS_PARENT_OF, oldest first, BEFORE any portrait below is painted.
    # A no-op for every soul the in-memory pass already settled. After the
    # COMMIT and outside any transaction: per-chunk auto-commit writes.
    try:
        from db import physique as _phys_skin
        _skin_w = _phys_skin.harmonise_skin_lines_db(conn)
        print(f"   * skin lines settled over the graph: {_skin_w} sheets rewritten")
    except Exception as _skin_db_exc:
        print(f"[physique] gen-time graph skin lines skipped: {_skin_db_exc}")

    # ---- EVERY MARRIAGE CARRIES THE DAY IT WAS MADE ----------------------
    # THE GRAPH HELD NO WEDDING. The timeline reckoned one on every read,
    # inside player_api, where no other lane could see it. The day is dealt
    # once (db/life_facts.wedding_day) and stamped onto both directed rows.
    #
    # WHY HERE, and each reason load-bearing:
    #   * after the COMMIT — `ensure_wed_column` is an ALTER, and Kuzu DDL
    #     auto-commits, so inside the gen transaction it would kill it;
    #   * after IS_PARENT_OF and MARRIED_TO are written — the ceiling for a
    #     couple with children is dealt back from the FIRST child's birth;
    #   * after the realm doctors — `ensure_noble_matches` marries the lord's
    #     grown siblings into the realm's other houses in there, and a pass
    #     that ran first would leave exactly those marriages dateless;
    #   * the world is stamped CURRENT above, so the boot's own wedding
    #     doctor will never run on this world: this call is its only chance.
    try:
        from db import life_facts as _life_facts
        _life_facts.ensure_wed_column(conn)
        _wed_n = _life_facts.stamp_weddings(conn, START_DATE)
        if _wed_n:
            print(f"   * {_wed_n} marriages given the day they were made")
    except Exception as _wed_exc:
        print(f"[weddings] gen-time stamp skipped: {_wed_exc}")

    # The lord's own attendant joins the intro cast (valet epic): the first
    # face the player meets on day one gets a painted likeness like the rest
    # of the household. Minted HERE — after the COMMIT, like the death
    # stamps above, because ensure_page leans on runtime schema (lazy ALTERs
    # and rel tables) and ANY failed statement inside the open gen
    # transaction rolls back the whole realm. Dressed explicitly: the page
    # is no curated station, so the dress is stamped as authored clothing,
    # which both the dossier's ATTIRE line and the painter read — text and
    # canvas cannot disagree.
    if _player_entry:
        try:
            from db.household_generator import ensure_page as _ens_pg
            _pg_fort_gen = None
            # Title seat FIRST: the player has no LOCATED_IN at gen time
            # (placement is the boot's business), but the capital is theirs
            # from the moment the titles are written.
            for _q in (
                    "MATCH (c:Character {id: $cid})-[:HOLDS_TITLE]->"
                    "(:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode)"
                    "-[:CONTAINS]->(f:LocationNode) "
                    "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1",
                    "MATCH (f:LocationNode)-[:CONTAINS]->(n:LocationNode)"
                    "<-[:LOCATED_IN]-(c:Character {id: $cid}) "
                    "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1",
                    "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
                    "-[:CONTAINS]->(n:LocationNode)<-[:LOCATED_IN]-"
                    "(c:Character {id: $cid}) "
                    "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1"):
                _fr = conn.execute(_q, {"cid": _pc.id})
                if _fr.has_next():
                    _pg_fort_gen = _fr.get_next()[0]
                    break
            _pg_cid_gen = (_ens_pg(conn, _pg_fort_gen, _pc.id)
                           if _pg_fort_gen else None)
            if _pg_cid_gen:
                # Dressed from his VALUES (clothes as values): ensure_page's
                # mint already dressed him through outfit_store.wear(); this
                # only catches a mint that could not.
                try:
                    from db.outfit_store import ensure_dressed as _pg_dress
                    _pg_dress(conn, _pg_cid_gen)
                except Exception as _pg_dx:
                    print(f"    * attendant dress skipped: {_pg_dx}")
                _intro_cast.append(_pg_cid_gen)
                print(f"    * The lord's own attendant joins the intro cast "
                      f"({_pg_cid_gen}).")
                # And he is ENRICHED at the forge, while the mind engine is
                # warm — a full soul from the first minute of play, never a
                # placeholder who settles his own parley. The LLM writes his
                # attire (station-guided) BEFORE the painters below read
                # Character.clothing, so text and canvas stay one. Headless
                # gens (no client) keep the placeholder + stamped dress; the
                # first spoken word enriches him then.
                if client is not None:
                    try:
                        import mainref
                        _M = mainref.live_main()
                        if _M is None:
                            # THE HONEST ANSWER, and a standing debt. The lazy
                            # enrichment door (generate_placeholder_character_
                            # on_demand and its ~400 lines of context-building
                            # and prompts) lives in main.py, and the gen child
                            # has no main. It never did — live_main() used to
                            # hand back population_engine itself and the call
                            # died on AttributeError into this same except, so
                            # the success line below has never once printed and
                            # the page has never once been enriched at the
                            # forge. Now it says so. Lifting that door into a
                            # db/ module is what makes this work.
                            print("    * gen-time page enrichment unavailable: "
                                  "the enrichment door still lives in main.py "
                                  "and the forge has no main — he is enriched "
                                  "on his first spoken word instead.")
                        else:
                            _M.generate_placeholder_character_on_demand(
                                conn, _pg_cid_gen)
                            print("    * The lord's own attendant is "
                                  "enriched at the forge.")
                    except Exception as _pg_enr:
                        print(f"    * gen-time page enrichment skipped: "
                              f"{_pg_enr}")
            else:
                print("    * gen-time page mint: no capital fort found — "
                      "the boot will mint him instead.")
        except Exception as _pg_exc:
            print(f"    * gen-time page mint skipped: {_pg_exc}")

    # ---- THE LORD'S PLAIN RIDING SET (Living Inn, "going plainly") --------
    #
    # A lord's own garments claim his rank, and garment buying is an unbuilt
    # epic, so a NEW world gives him one plain set of common cloth he may put
    # on to pass unmarked (db/wardrobe.seed_plain_set: kept CARRIED on his
    # person so the Dress chip reaches it at any inn, NOT worn). After the
    # COMMIT like every block in this stretch: it writes items outside the gen
    # transaction, and a failure here costs the set, never the world. An old
    # world is not repaired (the reroll policy).
    if _player_entry:
        try:
            from db import wardrobe as _wd_plain
            _plain = _wd_plain.seed_plain_set(conn, _pc.id)
            if _plain.get("ok"):
                print(f"    * The lord's plain riding set: {_plain['minted']} "
                      f"garments kept on his person.")
            else:
                print(f"    * plain riding set not seeded: {_plain.get('reason')}")
        except Exception as _pl_exc:
            print(f"    * plain riding set skipped: {_pl_exc}")

    # ---- A BOND IMPLIES ACQUAINTANCE, IN THE GRAPH AS WELL ---------------
    #
    # The met-gate up in the injection only refuses bonds between strangers.
    # It cannot on its own keep the two halves in step, because the doctors
    # that have just run mint HAS_MET from kin and shared roofs — not from
    # bonds — and `write_secret_pair_edges` mints its lover edge on its own
    # authority, outside the gate entirely. So every pair the forge actually
    # bonded is marked met HERE, after the doctors, and nothing downstream
    # can find a lover who is a stranger and strip the bond (or hang an
    # orange wisp over a face the lord is supposed to know).
    #
    # Runs after the COMMIT and after the doctors, like every other block in
    # this stretch: these open their own transactions, and a failure must
    # cost acquaintance, never the world.
    try:
        from db.acquaintance import ensure_has_met as _ehm
        from db.name_knowledge import ensure_knows_name as _ekn
        _met_marked = set()

        def _mark_met(a_id, b_id):
            if not a_id or not b_id or a_id == b_id:
                return
            key = frozenset((a_id, b_id))
            if key in _met_marked:
                return
            _met_marked.add(key)
            _ehm(conn, a_id, b_id)

        for _bp_a, _bp_b in (getattr(realm, "gen_bond_pairs", None) or []):
            _mark_met(_bp_a, _bp_b)
        for _sp in (getattr(realm, "secret_pairs", None) or []):
            _mark_met(_sp[0], _sp[1])

        # The souls fetched from the OTHER court are strangers to the graph in
        # every way — no kin edge, no shared roof, no household mesh. They are
        # met, they are NAMED in both directions (a lover whose name you
        # cannot say is a stranger wearing a bond), and they join the intro
        # cast so the painter gives them a face like the rest of it.
        for _x_cid, _x_kind, _x_name in (getattr(realm, "gen_met_extra", None) or []):
            _mark_met(player_id, _x_cid)
            _ekn(conn, player_id, _x_cid, "forge-bond", 0)
            _ekn(conn, _x_cid, player_id, "forge-bond", 0)
            if _x_cid not in _intro_cast:
                _intro_cast.append(_x_cid)
                print(f"    * {_x_name} joins the intro cast as the lord's "
                      f"{_x_kind} from the other court.")

        # THE SPRINKLING of his own keep's adults he is known to have met
        # (sprinkle_lord_acquaintances): met and named both ways, no intro-cast
        # seat. Each was forced eager at the tier pass, so none is a met
        # placeholder (memory law: ensure_has_met would have to queue one).
        for _la_cid, _la_name in (getattr(realm, "gen_lord_acquaintances", None) or []):
            _mark_met(player_id, _la_cid)
            _ekn(conn, player_id, _la_cid, "forge-bond", 0)
            _ekn(conn, _la_cid, player_id, "forge-bond", 0)

        # AND EVERY OTHER SOUL OF HIS CIRCLE. A lover or a rival at his own
        # seat is no less a face the intro draws than one fetched across the
        # courts; mint acquaintance and name knowledge so neither is a stranger.
        for _pb_cid, _pb_kind, _pb_name in (getattr(realm, "player_bonds", None) or []):
            _mark_met(player_id, _pb_cid)
            _ekn(conn, player_id, _pb_cid, "forge-bond", 0)
            _ekn(conn, _pb_cid, player_id, "forge-bond", 0)
            if _pb_cid not in _intro_cast:
                _intro_cast.append(_pb_cid)
                print(f"    * {_pb_name} joins the intro cast as the lord's "
                      f"{_pb_kind}.")

        # Bond souls (lovers, friends, rivals) holding an edge to the player
        # that were formed organically outside the initial player_bonds pool.
        try:
            _added_bond_cast = 0
            if player_id:
                _seen = set(_intro_cast)
                for _rel in ("IS_LOVER", "IS_FRIEND", "IS_RIVAL"):
                    _res = conn.execute(
                        f"MATCH (p:Character {{id: $pid}})-[:{_rel}]-(c:Character) "
                        "WHERE coalesce(c.is_dead, false) = false AND c.id <> $pid "
                        "RETURN c.id ORDER BY c.id",
                        {"pid": player_id}
                    )
                    while _res.has_next():
                        _row = _res.get_next()
                        if not _row or not _row[0]:
                            continue
                        _cid = _row[0]
                        if _cid in _seen:
                            continue
                        _seen.add(_cid)
                        _ch = _chars_by_id.get(_cid) if '_chars_by_id' in locals() else None
                        if _ch is None and hasattr(realm, "characters"):
                            _ch = next((e["char"] for e in realm.characters if e.get("char") and e["char"].id == _cid), None)
                        if _ch and getattr(_ch, "gen_dead", False):
                            continue
                        _intro_cast.append(_cid)
                        _added_bond_cast += 1
                        _mark_met(player_id, _cid)
                        _ekn(conn, player_id, _cid, "forge-bond", 0)
                        _ekn(conn, _cid, player_id, "forge-bond", 0)
            print(f"[intro] cast += {_added_bond_cast} bond soul(s) for the painter")
        except Exception as _bcast_exc:
            print(f"[intro] cast bond souls skipped: {_bcast_exc}")

        print(f"   * {len(_met_marked)} bonded pairs marked as met in the graph")
    except Exception as _bm_exc:
        print(f"[bonds] gen-time acquaintance marking skipped: {_bm_exc}")

    # ---- THE OPENING HOOK, MADE TRUE IN THE GRAPH (db/opening_hook.py) ------
    # The line is already in the county blob; this is what puts it in the
    # DOSSIERS: the lord's KNOWS_FACT 'secret' (and name) for both souls of an
    # exposure, and a check that a feud's IS_RIVAL edges really exist. Here and
    # not earlier: it needs the doctors' HAS_MET and the bond edges written,
    # and KNOWS_FACT writes must sit outside the gen transaction. BEFORE the
    # chronicle below, which reads the line, the kind and the cast.
    try:
        from db import opening_hook as _oh_post
        for _oh_cid in _oh_post.write_facts(conn, realm, player_id)["cast"]:
            if _oh_cid not in _intro_cast:
                _intro_cast.append(_oh_cid)
    except Exception as _ohp:
        print(f"[opening] graph facts skipped: {_ohp}")

    # EVERY MAN'S BEARD, before the painters below read the sheet. The realm's
    # own cast was stamped in memory before enrichment; this reaches every man
    # minted since without one (the realm doctors' rulers, courts and
    # households) from the graph's PUBLIC faith and his roles. Write once.
    try:
        from db import physique as _physique_beard
        _bearded = _physique_beard.ensure_facial_hair(conn)
        if _bearded:
            print(f"[physique] stamped facial hair for {_bearded} men")
    except Exception as _beard_exc:
        print(f"[physique] gen-time facial hair skipped: {_beard_exc}")

    # Every soul minted since the BIRTH doctor "dress" (the attendant, above)
    # dressed from its VALUES before the painters read Character.clothing —
    # the derived sentence, so the dossier's ATTIRE line and the portrait
    # below wear the exact same outfit. ensure_outfits no longer writes
    # clothing itself; it dresses the undressed through outfit_store.wear().
    try:
        import db.portrait as _portrait
        _dressed = _portrait.ensure_outfits(conn)
        if _dressed:
            print(f"[outfits] dressed {_dressed} late-minted souls from their values")
    except Exception as _outfit_exc:
        print(f"[outfits] gen-time dressing skipped: {_outfit_exc}")

    # ---- THE ANNALS: THE PAST, RECORDED (Past as Deeds D4, plan R1) --------
    # The skeleton (births, weddings, deaths, funerals, widowhoods, losses,
    # investitures) for EVERY soul, then the colour of the EAGER tier — the
    # souls whose memories are written next. WHY HERE, each load-bearing:
    #   * after stamp_weddings — a wedding deed is dated by MARRIED_TO.wed;
    #   * after the BIRTH doctors and the page mint — the households, rulers
    #     and the attendant they mint have a past too;
    #   * BEFORE the memories below and generate_turn0_edge_memories — a
    #     memory must never tell of a wedding the record does not hold;
    #   * after the COMMIT and outside any transaction — deed_batch writes in
    #     auto-commit chunks, and a failed statement inside a Kuzu transaction
    #     aborts it.
    # A failure is not fatal: the world is stamped one revision short so the
    # boot's `annals` migration builds the skeleton instead.
    _annals_ok = False
    try:
        progress.report("souls", 62.0, "Writing the annals of the realm")
        from db import annals as _annals
        _sk = _annals.build_skeleton(conn, START_DATE)
        _eager_cids = [e["char"].id for e in realm.characters
                       if getattr(e["char"], "enrich_tier", enrich_tier.TIER_EAGER)
                       == enrich_tier.TIER_EAGER
                       and not getattr(e["char"], "gen_dead", False)]
        for _ic in _intro_cast:
            if _ic not in _eager_cids:
                _eager_cids.append(_ic)
        # The wizard's "Past loves" choice (world_params.PlayerParams.romantic_past).
        _romance_ok = getattr(getattr(params, "player", None), "romantic_past", "fate") != "none"
        _col = _annals.colour_many(conn, _eager_cids, START_DATE, player_romance=_romance_ok)
        _annals_ok = True
        print(f"[annals] skeleton {_sk}; colour of {_col.get('souls', 0)} eager "
              f"souls {_col}")
    except Exception as _an_exc:
        print(f"[annals] gen-time annals skipped: {_an_exc}")
        try:
            from db import world_doctors as _wd_an
            _wd_an.stamp_current(conn, _wd_an.ANNALS_REVISION - 1)
        except Exception:
            pass

    # ---- A DEED SHARED IS A FACE MET (bug inbox 10-29) -----------------------
    # The Annals deal the lord deeds of his past (a hunt he hosted, a feast)
    # beside other souls, and the deed sheet then named a companion "A man":
    # he was never marked met. Every soul sharing a deed the lord was part of
    # AND knows is met and named both ways. A gathering of more than 12 is a
    # crowd, not a meeting, and is skipped. After the Annals (they write the
    # deeds), outside any transaction, fail-soft.
    try:
        if player_id:
            from db.acquaintance import ensure_has_met as _ehm_dd
            from db.name_knowledge import ensure_knows_name as _ekn_dd
            _dd_res = conn.execute(
                "MATCH (p:Character {id: $pid})-[:INVOLVED_IN]->(d:Deed), "
                "(p)-[:KNOWS_DEED]->(d), (c:Character)-[:INVOLVED_IN]->(d) "
                "WHERE c.id <> $pid AND coalesce(c.is_dead, false) = false "   # the gen-dead parents are never met (gen_dead_probe)
                "RETURN d.id, c.id", {"pid": player_id})
            _dd_by = {}
            while _dd_res.has_next():
                _dd_d, _dd_c = _dd_res.get_next()
                _dd_by.setdefault(_dd_d, set()).add(_dd_c)
            _dd_met = set()
            for _dd_d, _dd_cs in sorted(_dd_by.items()):
                if len(_dd_cs) > 12:
                    continue
                _dd_met |= _dd_cs
            for _dd_c in sorted(_dd_met):
                _ehm_dd(conn, player_id, _dd_c)
                _ekn_dd(conn, player_id, _dd_c, "forge-deed", 0)
                _ekn_dd(conn, _dd_c, player_id, "forge-deed", 0)
            if _dd_met:
                print(f"[annals] the lord has met {len(_dd_met)} soul(s) of his own deeds")
    except Exception as _dd_exc:
        print(f"[annals] deed acquaintance skipped: {_dd_exc}")

    # ---- THE LORD'S LOVERS MARK HIM (user, 2026-10-30) ----------------------
    # A lover is a bed shared: the same law as a live intimacy
    # (deeds.intimacy_traits) - one sex makes both Against Nature, close kin
    # both Incestuous. (Adulterer at the forge is _law_adulterer's.) Every
    # IS_LOVER of the lord, however it formed. Outside any transaction.
    try:
        if player_id:
            from db import deeds as _deeds_gl
            _gl = conn.execute("MATCH (p:Character {id: $pid})-[:IS_LOVER]-(c:Character) "
                               "RETURN DISTINCT c.id", {"pid": player_id})
            _gl_ids = []
            while _gl.has_next():
                _gl_ids.append(_gl.get_next()[0])
            for _gl_c in sorted(set(_gl_ids)):
                # wed False both: _law_adulterer owns Adulterer at the forge
                for _gc, _gts in _deeds_gl.pair_traits(
                        conn, player_id, _gl_c, wed={player_id: False, _gl_c: False}).items():
                    for _gt in _gts:
                        _deeds_gl._add_hidden(conn, _gc, _gt)
        # P7: the NPC pairs hold the same marks (one pair table, deeds.implied_traits):
        # Against Nature and Incestuous both ways; Adulterer stays the forge's own
        # (_law_adulterer) so it is NOT stamped here.
        from db import deeds as _deeds_np
        _np = conn.execute("MATCH (a:Character)-[:IS_LOVER]-(b:Character) "
                           "WHERE a.id < b.id RETURN a.id, b.id")
        _np_pairs = []
        while _np.has_next():
            _np_pairs.append(tuple(_np.get_next()))
        for _a, _b in _np_pairs:
            if player_id in (_a, _b):
                continue
            for _cid, _ts in _deeds_np.pair_traits(conn, _a, _b, wed={_a: False, _b: False}).items():
                for _t in _ts:
                    _deeds_np._add_hidden(conn, _cid, _t)
    except Exception as _gl_exc:
        print(f"[forge] lover traits skipped: {_gl_exc}")

    # ---- NO LONE TWO-WAY TRAIT (user, drama arcs round 7) -----------------
    # The Against Nature and scandal rolls live in generate_character, so the
    # households' servants and the doctors' rulers minted above hold
    # Adulterer, Incestuous or Against Nature with no second soul behind it:
    # assign_secret_partners never saw them. Every holder now ends with a deed
    # for the trait (db/past_dealer.settle_lone_two_way): its live lover's,
    # else a PAST affair or night with a fitting soul of its county, else a
    # thin townsperson of its town, else the trait goes. AFTER the Annals, so
    # Stage C deals exactly what it dealt; after every wedding is stamped, so
    # the adultery law reads the marriages the record holds. Outside any
    # transaction (auto-commit writes, Kuzu law 10). Never the lord's: he is
    # no holder here, and never a new partner, nor are his spouses and
    # concubines or the opening hook's cast.
    try:
        from db import past_dealer as _past_lone
        _lone_by_id = {e["char"].id: e["char"] for e in realm.characters}
        _lone_excl = set()
        for _e in realm.characters:
            if _e.get("relation") in ("Spouse", "Concubine") and \
                    _e.get("relative_to") is not None and \
                    _e["relative_to"].id == player_id:
                _lone_excl.add(_e["char"].id)
        try:
            from db import opening_hook as _oh_lone
            _lone_excl |= set(_oh_lone.cast_ids(realm))
        except Exception:
            pass

        def _lone_since(a, b):
            _sp = getattr(_lone_by_id.get(a), "secret_partner", None) or {}
            return _sp.get("since") if _sp.get("id") == b else None

        def _lone_drop(cid, trait):
            _c = _lone_by_id.get(cid)
            if _c is not None:
                _c.hidden_traits = [t for t in (_c.hidden_traits or []) if t != trait]

        def _lone_change(s):
            _c = _lone_by_id.get(s.id)
            if _c is not None:
                _c.hidden_traits = list(s.hidden_traits)
                _c.sexuality = s.sexuality
        realm.lone_two_way = _past_lone.settle_lone_two_way(
            conn, START_DATE, player_id, exclude=_lone_excl,
            since_of=_lone_since, on_drop=_lone_drop, on_change=_lone_change)
        _lt = realm.lone_two_way
        print(f"[past] lone two-way traits: {_lt['traits']} held by "
              f"{_lt['holders']} soul(s); {_lt['backed']} already backed, "
              f"{_lt['live']} live pair(s) written, {_lt['dealt']} past deed(s) "
              f"({_lt['full']} with a full soul, {_lt['thin']} with a thin "
              f"townsperson, {_lt['kin']} with kin), {len(_lt['dropped'])} dropped")
    except Exception as _lone_exc:
        import traceback as _lone_tb
        _lone_tb.print_exc()
        print(f"[past] the lone two-way pass skipped: {_lone_exc}")

    try:
        from db import paternity as _paternity_wg
        _paternity_wg.settle_worldgen(conn)
    except Exception as _pat_exc:
        print(f"[paternity] worldgen settle skipped: {_pat_exc}")

    # THE HOUSEHOLD'S SOULS AND THEIR MEMORIES — STAMPED, NOT WRITTEN.
    #
    # THE SEPARATE GEN-TIME SOUL CALL IS RETIRED (§9, 2026-09-03). A soul sheet
    # (likes, dislikes, the wound, the reaction ladder) used to be a second LLM
    # call made right here, pooled across the llama slots, because two readers
    # run before anybody has spoken and both found an empty column:
    #   * the chronicle's "you" slide reads the PLAYER's sheet for the likes
    #     and dislikes it shows — and it is generated a few lines below;
    #   * anything that wants the intro cast's inner life before first contact.
    # Both are still served — but the sheet now comes back from the SAME call
    # that wrote the outward sheet (db/whole_soul.py, dispatched by
    # _whole_soul_call in run_pipeline), along with the soul's own memories.
    #
    # That pass runs against in-memory MockCharacters, long before this
    # connection exists, so the inner life and the memories were stashed on the
    # char and are persisted HERE, where the graph is open. `c.soul` is written
    # by the very statement soul.ensure_soul uses; the memories go through
    # memory_gen.write_parsed, the one door that composes the beats, cleans the
    # shapes, screens the faith and dates each memory from the `age_at` the
    # model gave it. Nothing below reimplements any of that.
    #
    # A soul the merged call never covered (a thin tier, or a call that failed
    # to the outward-only fallback) is left alone: soul.ensure_soul on the first
    # parley turn fills the SHEET. Memories have no such lazy door any more
    # (the intro pass is retired and first contact calls only ensure_soul), so
    # the rescue sweep below is what guarantees they are never left without.
    try:
        progress.report("souls", 62.0, "Writing the household's souls")
        from db import memory_gen as _mg_whole
        _stamped_souls, _stamped_mems = 0, 0
        for entry in realm.characters:
            char = entry["char"]
            _sheet = getattr(char, "_soul_sheet", None)
            if _sheet:
                try:
                    conn.execute(
                        "MATCH (c:Character {id: $id}) SET c.soul = $s",
                        {"id": char.id, "s": json.dumps(_sheet)})
                    _stamped_souls += 1
                except Exception as _s3:
                    print(f"[soul] gen-time write skipped for "
                          f"{getattr(char, 'name', char.id)}: {_s3}")
        # THE EAGER TIER'S MEMORIES ARE WRITTEN AFTER THE ANNALS (Past as
        # Deeds D4, plan R1). The merged whole-soul call above still returns
        # `long_term_memories` (its prompt is unchanged), but they were written
        # on in-memory MockCharacters BEFORE any record of the past existed,
        # so they are no longer persisted (_apply_whole_soul drops them): a
        # memory must never tell of a wedding the record does not hold. Every
        # eager soul the pass attempted is written here by the standalone
        # door, now that the Annals stand. COST: one more LLM call per such
        # soul at the forge (it used to be only the ones whose merged call
        # failed).
        #
        # This also closes THE MEMORY HOLE it used to close as a rescue sweep:
        # a soul whose merged call failed to the outward-only fallback is no
        # longer left without memories.
        #
        # The calls go out ACROSS THE LLAMA SLOTS, like the enrichment pass:
        # one at a time they would add minutes to the forge. The graph is
        # touched only on this thread (payloads read before, memories written
        # after — one Kuzu connection is never shared across threads); the
        # pool holds nothing but the completions. A soul whose call came back
        # empty gets one more try through the standalone door
        # (write_memories_for: idempotent, never raises).
        if client is not None:
            from concurrent.futures import ThreadPoolExecutor as _MemPool
            _mem_todo = []
            for entry in realm.characters:
                char = entry["char"]
                if not getattr(char, "_enrich_attempted", False):
                    continue
                if getattr(char, "gen_dead", False) or is_infant(char.age):
                    continue
                try:
                    if _mg_whole.has_memories(conn, char.id):
                        continue
                    _pl, _dt = _mg_whole.build_memory_payload(
                        conn, char.id, game_date=START_DATE)
                    if _pl and not _mg_whole.is_infant(_pl):
                        _mem_todo.append((char, _pl, _dt))
                except Exception as _p3:
                    print(f"[memory_gen] gen-time payload skipped for "
                          f"{getattr(char, 'name', char.id)}: {_p3}")
            _mem_sys = _mg_whole.memory_system_prompt()

            def _mem_ask(item):
                try:
                    return _mg_whole.chat_json(
                        client, _mem_sys, json.dumps(item[1], default=str),
                        temperature=0.75, max_tokens=1400, timeout=45.0)
                except Exception as _a3:
                    print(f"[memory_gen] gen-time call failed for "
                          f"{getattr(item[0], 'name', item[0].id)}: {_a3}")
                    return None
            _mem_answers = []
            if _mem_todo:
                with _MemPool(max_workers=max(1, _llm_slot_count())) as _mp:
                    _mem_answers = list(_mp.map(_mem_ask, _mem_todo))
            print(f"[memory_gen] {len(_mem_todo)} eager soul(s) sent for "
                  f"memories after the annals")
            for (char, _pl, _dt), _data in zip(_mem_todo, _mem_answers):
                try:
                    if _data:
                        _stamped_mems += _mg_whole.write_parsed(
                            conn, char.id, _data, _dt, game_date=START_DATE)
                    else:
                        _stamped_mems += _mg_whole.write_memories_for(
                            conn, client, char.id, game_date=START_DATE)
                except Exception as _r3:
                    print(f"[memory_gen] gen-time memories skipped for "
                          f"{getattr(char, 'name', char.id)}: {_r3}")
        print(f"[soul] stamped {_stamped_souls} merged soul sheets and "
              f"{_stamped_mems} memories at the forge")
    except Exception as _soul_exc:
        # A world whose sheets were not stamped is not broken — the first
        # parley fills each one lazily, exactly as it always did.
        print(f"[soul] gen-time soul stamp skipped: {_soul_exc}")

    # EDGE MEMORIES 2.0: Deep, asymmetric shared histories between the player
    # and their core circle (spouse, kin, council, rivals, lovers) generated
    # while llama is warm, before pregenerate_intro and the painter model swap.
    if client is not None:
        try:
            from db import edge_memory_engine as _eme
            # Its OWN stage key and its OWN integer band (62..64). "memories"
            # is already spoken for above (reported at 39), and the reporter
            # takes int(pct) and clamps monotonic — a 62.0..62.9 sub-range
            # never moved the bar by a single pixel.
            progress.report("histories", 62, "Weaving shared histories between souls")
            _eme.generate_turn0_edge_memories(conn, client, game_date=START_DATE, progress=progress)
        except Exception as _em_exc:
            print(f"[edge_memories] gen-time generation skipped: {_em_exc}")

    # THE CHRONICLE, written NOW while the mind engine is still warm. The lazy
    # /api/player/intro path would generate it on first fetch — but that fetch
    # lands right after the painters below KILL llama for the image model, so it
    # is down and the whole chronicle silently falls back to the template (this is
    # why the lord's own intro came out canned while every other soul got rich
    # enrichment). Freeze it here, before the swap. Best-effort; the lazy path
    # (template fallback) stays as the safety net.
    if client is not None:
        try:
            import player_api
            progress.report("chronicle", 65, "The chronicler takes up the quill")
            player_api.pregenerate_intro(conn, client)
        except Exception as _intro_exc:
            print(f"[intro] gen-time pre-generation skipped: {_intro_exc}")

    # THE FIRST FORTNIGHT OF DRAMA, SEEDED HERE AND NOT IN THE PLAYER'S FIRST CLICK (bug inbox
    # 11-23, report 20261123-165045: the first message of a new game took 9.4 s, ~5 s of it
    # the home keep's 14-day backfill, drama_engine.ensure_seeded, run inside the first minute's
    # clock advance). Rooms and household exist by now (the player's county is materialized
    # eagerly, the realm and household doctors ran). The forge seeds the days BEFORE the start
    # (their feasts, holy days and beats; no empty pre-start sittings); the first tick then
    # seeds only the first day, ~0.7 s, in the live server. Outside any transaction.
    # Fail-soft: a keep without plan rooms yet seeds nothing, no marker is written, and the
    # first tick pays as before.
    try:
        if player_id:
            from db import drama_engine as _de_fg
            import player_api as _pa_fg
            from db import moot_session as _ms_fg
            # The canonical seat (review 11-23): his PRIMARY county (title_player first, never a
            # bare first title) and its own fortification, one or two CONTAINS hops down (a
            # town castle sits under its settlement).
            _fg_fort = _ms_fg.seat_fort_of_county(conn, _pa_fg.primary_seat(conn, player_id)[1])
            if _fg_fort:
                # The drama tables' own columns: a headless forge never ran pregenerate_intro,
                # the only other place the forge creates them (review 11-23, Kuzu law #9).
                _de_fg.ensure_schema(conn)
                _fg_t0 = time.perf_counter()
                # The fortnight BEFORE the start only (review 11-23): the first day, and its
                # council, are seeded by the first tick in the live server, where every docket
                # adapter can read the world (see ensure_seeded's `until`).
                _de_fg.ensure_seeded(conn, _fg_fort, until=START_DATE - datetime.timedelta(days=1))
                # calm-tide: Day 1 is New Year's Day - its hall revel exists before the
                # first click (seed_new_year_revel is idempotent; the first tick's own
                # seeding of 1 Jan then finds it already there).
                try:
                    from db import holy_day as _hd_fg, religion_ceremonies as _rc_fg
                    if _hd_fg.is_new_year(START_DATE):
                        _rc_fg.seed_new_year_revel(conn, _fg_fort, START_DATE)
                except Exception as _ny_exc:
                    print(f"[drama] New Year revel seed skipped: {_ny_exc}")
                _fg_mark = _de_fg._fort_blob(conn, _fg_fort).get("drama_seeded_until")
                print(f"[drama] {_fg_fort} backfilled ahead of the first click "
                      f"(marker {_fg_mark}) in {time.perf_counter() - _fg_t0:.2f}s")
    except Exception as _fg_exc:
        print(f"[drama] gen-time backfill skipped: {_fg_exc}")

    # THE PAINTERS. Last of all, because two things must be true first: the cast
    # must be named and DRESSED (enrichment writes Character.clothing, which the
    # portrait paints literally), and the dialogue model must be finished with
    # the GPU — enrichment is the last thing that wants it. That makes this the
    # one model swap in the whole game that costs the player nothing: llama dies
    # here and is relaunched at the next boot, while they read the intro.
    if getattr(params, "portraits", True) and _intro_cast:
        try:
            import portrait_engine
            progress.report("portraits", 66,
                            "Sitting the household for their portraits")
            painted = portrait_engine.paint_cast(
                conn, _intro_cast, progress=progress,
                lo=66, warm_hi=70, hi=99)
            print(f"[portraits] painted {painted}/{len(_intro_cast)} of the intro cast")
        except Exception as _p_exc:
            # A world with no faces is still a world. Never fail the forge for this.
            print(f"[portraits] gen-time painting skipped: {_p_exc}")
    else:
        # Nobody to paint after all — give the prewarmed painter back rather
        # than leave it sitting on the card until this child process exits.
        try:
            import portrait_engine
            portrait_engine.release_prewarm()
        except Exception:
            pass

    # SEAL AND RELEASE THE FILE HERE, before the forge reports "ready" (bug
    # 11-23: a new world failed to open). `del` alone left the Database to
    # close whenever its last reference died -- at interpreter exit, after
    # progress.done() -- and with auto_checkpoint off (kuzu_stmt_cache) that
    # close folds the whole forge's WAL, seconds of work. The client activates
    # the moment it reads "ready", the relaunched backend found the file still
    # locked ("Could not set lock on file") and died. An explicit CHECKPOINT
    # and close make the lock drop before _finalize_meta/done are written.
    try:
        conn.execute("CHECKPOINT")
    except Exception as _cp_exc:
        print(f"[forge] final CHECKPOINT failed (the close folds it instead): {_cp_exc}")
    conn.close()
    db.close()
    del conn
    del db

# --- THE ENRICHMENT SYSTEM PROMPTS (world-gen), lifted into templates -----------
# Four system messages are built from these: the batch adult / child ones and the
# one-soul-per-call adult / child ones. The shared blocks (MATURE_CONTENT,
# SECRET_PARTICULARS, AUTHENTIC_PROSE, DRESS_BY_STATION, the field rules) are
# joined in code; the glue newlines live in _build_*_system_prompt, not here.
# The only slot is {year} (START_DATE.year).
ENRICH_BATCH_ADULT_HEAD = (
    "You are an expert medieval world builder.\n"
    "For each of the given character slot profiles, enrich them by returning their physical appearance, goals, a vocal profile, and a secret, appropriate for a {year} medieval setting.")

ENRICH_BATCH_CHILD_HEAD = (
    "You are an expert medieval world builder.\n"
    "For each of the given character slot profiles, enrich them by returning their physical appearance, goals, a vocal profile, and a deep secret appropriate for a young child (under 13) in a {year} medieval setting.")

# The reply shape of the batch call (adult and child alike).
ENRICH_BATCH_SCHEMA = (
    "Return STRICTLY a JSON object with a 'characters' key containing an array of objects mapping slot ID:\n"
    "{\n"
    "  \"characters\": [\n"
    "    {\n"
    "      \"id\": \"<string: character id>\",\n"
    "      \"goals\": [\"Goal 1\", \"Goal 2\", \"Goal 3\"],\n"
    "      \"personality_description\": \"<string>\",\n"
    "      \"physical_description\": \"<string>\",\n"
    "      \"secret\": \"<string — one concrete private fact, with its particulars; about faith ONLY if the profile carries 'secret_faith'>\",\n"
    "      \"voice_profile\": \"<string>\"\n"
    "    },\n"
    "    ...\n"
    "  ]\n"
    "}")

ENRICH_ONE_ADULT_HEAD = (
    "You are an expert medieval world builder.\n"
    "Enrich this character slot with physical appearance, goals, a vocal profile, and a secret, for a {year} medieval setting.")

ENRICH_ONE_ADULT_RULES = (
    "Use the exact same rules: 3 trait-consistent goals, plain physical description, and voice. Where the profile carries 'face_flaws', those features are CANON exactly like the physique line: write them into the face in physical_description, plainly and at their full severity.")

# The secret and voice instructions of the one-soul adult call (two lines).
ENRICH_ONE_ADULT_SECRET_VOICE = (
    "secret: revolve it around this soul's HIDDEN TRAIT when they have one -- a hidden scandalous ACT (Thief, Adulterer, Murderer, etc.) becomes the grounded story behind the deed, with the PARTICULARS demanded above (who with or to, when, how long, how much); a hidden personality CONDITION (ADHD, Schizoid, etc.) a quieter private struggle. A 'secret_domain' field: the small private secret lives INSIDE that domain, grown from THIS soul's trade, kin or memories -- concrete and human, never empty. The best secrets here are ordinary and human: coin owed, a promise broken, a cowardice nobody saw; a bedding or a crime is never one of them, because the realm deals those as deeds and names them in the profile; nor is another soul's crime. The secret is this soul's own matter, and anyone else in it is named by trade or kinship, never given a name the profile does not hold. Write faith-related secrets ONLY when the profile carries a 'secret_faith' field.\n"
    "voice_profile: one plain sentence on how THIS soul actually speaks in period English (clipped or voluble, blunt or deferential); no modern register.")

ENRICH_ONE_CHILD_HEAD = (
    "You are an expert medieval world builder.\n"
    "Enrich this character slot with physical appearance, goals, a vocal profile, and a deep secret appropriate for a young child (under 13) in a {year} medieval setting.")

ENRICH_ONE_CHILD_RULES = (
    "Use the exact same rules: 3 childish goals, child personality/physical descriptions, voice, innocent secret. Where the profile carries 'face_flaws', those features are CANON exactly like the physique line: write them into the face in physical_description, plainly and at their full severity. Wholesome and innocent throughout.")

# The reply shape of the one-soul call (adult and child alike).
ENRICH_ONE_SCHEMA = (
    "Return STRICTLY a JSON object matching this schema:\n"
    "{\n"
    "  \"goals\": [\"Goal 1\", \"Goal 2\", \"Goal 3\"],\n"
    "  \"personality_description\": \"<string>\",\n"
    "  \"physical_description\": \"<string>\",\n"
    "  \"secret\": \"<string — one concrete private fact, with its particulars; about faith ONLY if the profile carries 'secret_faith'>\",\n"
    "  \"voice_profile\": \"<string>\"\n"
    "}")


def _build_system_prompt(is_child):
    """The BATCH enrichment system message (adult or child)."""
    from prompt_fill import fill
    from db import gen_style as _gs      # through the module: an editor save reaches us
    year = START_DATE.year
    if is_child:
        return (fill(ENRICH_BATCH_CHILD_HEAD, year=year) + "\n\n"
                + _gs.AUTHENTIC_PROSE
                + CHILD_FIELD_RULES
                + ENRICH_BATCH_SCHEMA)
    return (fill(ENRICH_BATCH_ADULT_HEAD, year=year) + "\n\n"
            + _gs.MATURE_CONTENT + _gs.SECRET_PARTICULARS + _gs.AUTHENTIC_PROSE
            + ADULT_FIELD_RULES
            + ENRICH_BATCH_SCHEMA)


def _build_individual_system_prompt(is_child):
    """The ONE-SOUL-PER-CALL enrichment system message (adult or child)."""
    from prompt_fill import fill
    from db import gen_style as _gs
    year = START_DATE.year
    if is_child:
        return (fill(ENRICH_ONE_CHILD_HEAD, year=year) + "\n\n"
                + _gs.AUTHENTIC_PROSE
                + ENRICH_ONE_CHILD_RULES + "\n"
                + _gs.DRESS_BY_STATION + "\n"
                + ENRICH_ONE_SCHEMA)
    return (fill(ENRICH_ONE_ADULT_HEAD, year=year) + "\n\n"
            + _gs.MATURE_CONTENT + _gs.SECRET_PARTICULARS + _gs.AUTHENTIC_PROSE
            + ENRICH_ONE_ADULT_RULES + "\n"
            + _gs.DRESS_BY_STATION + "\n"
            + ENRICH_ONE_ADULT_SECRET_VOICE + "\n"
            + ENRICH_ONE_SCHEMA)


def run_pipeline(params=None, progress=None):
    if params is None:
        params = world_params.WorldGenParams.defaults()
    if progress is None:
        from db.gen_progress import NullReporter
        progress = NullReporter()
    pp = params.player

    print("=== TURN 0 POPULATION PIPELINE ===")
    progress.report("init", 1, "Assembling the realm")
    if params.seed is not None:
        random.seed(params.seed)
    # THE SCANDAL DIAL, SET ONCE AND BEFORE THE FIRST SOUL. generator.py holds
    # these as module state because generate_character has twenty-two call
    # sites and never sees `params`; this is the single place the wizard's
    # choice crosses into it. It must stand before the player is generated a
    # few lines below, or the lord alone is forged at yesterday's odds.
    generator.set_scandal_rates(
        scandal=world_params.scandal_rate(pp.scandal_level))
    realm = Realm()
    # Anyone added without a faith of their own takes THIS one — the player's,
    # which is the realm's. (It used to be Catholic, unconditionally, which
    # seeded Catholics through a pagan world; see Realm.add.)
    realm.default_religion_id = pp.religion_id or _realm_religion(pp)
    print(f"   * realm faith: {realm.default_religion_id} "
          f"(the default for any soul added without one)")

    # ---- The player, from wizard params (defaults reproduce the old world) --
    first_pool = world_params.MALE_NAMES if pp.gender == "Male" else world_params.FEMALE_NAMES
    player_first = pp.first_name or random.choice(first_pool)
    player_dynasty_name = pp.dynasty or f"of {pp.capital_name}"
    player = generate_character(
        world_params.tier_styled_name(pp.ruler_tier, pp.gender, player_first, player_dynasty_name),
        pp.age, pp.gender, pp.ruler_tier, is_noble=True, current_date=START_DATE)
    player.religion_id = pp.religion_id
    if pp.traits:
        # Picked traits replace the roll wholesale — they were validated
        # against the mutually-exclusive groups already.
        player.visible_traits = list(pp.traits)
    if pp.physical_traits:
        player.physical_traits = list(pp.physical_traits)
    else:
        # "Fate decides" must not saddle the player with a hidden Hideous or
        # Frail they never chose and can never see — the enricher renders the
        # trait faithfully and the player just reads an inexplicable ruin of a
        # face. Negative looks are opt-in via the wizard; fate keeps the rest.
        player.physical_traits = [
            t for t in player.physical_traits if t not in ("Homely", "Hideous", "Frail")]
        # FATE CANNOT CONTRADICT A PICK (appearance, review decision 5): a
        # fate-dealt trait the wizard's Appearance picks contradict — Albino
        # against a picked brown hair, a Giant against a picked ordinary
        # height, Hunchbacked against picked broad shoulders — is struck, as
        # the negative looks are above. No draw is made: blank picks strike
        # nothing and the lord is the one fate dealt.
        if pp.appearance:
            from db.physique import conflicting_traits as _conflicting
            _against = set(_conflicting(pp.appearance, pp.gender, pp.age))
            if _against & set(player.physical_traits):
                print(f"   * fate's {sorted(_against & set(player.physical_traits))} "
                      f"struck: the wizard's appearance picks contradict them")
                player.physical_traits = [
                    t for t in player.physical_traits if t not in _against]
    # The body sheet was rolled inside generate_character, from the traits FATE
    # gave him — before either branch above replaced them with the wizard's. It
    # has to be rolled again or it describes a man who no longer exists: pick
    # Albino and physique.roll_physique is never told, so it hands back the
    # brown hair it rolled for the fate-self, the dossier says white (the
    # enricher reads the traits) and the portrait paints brown (age_skin reads
    # the sheet). ensure_physique() only backfills EMPTY sheets, so nothing
    # downstream ever repaired it. _sibling_inherit has always done this.
    # Unconditional: BOTH branches above rewrite the list (the else strips the
    # negative looks fate handed out), so the sheet is stale either way.
    # His faith is already set (above); an empty one waits for the realm
    # pass after the court is seated, which stamps the realm's.
    # A VAMPIRE LORD (vampires epic V1, R14): the secrets he ends with are
    # the wizard's if he chose any, else fate's. A vampire's body is Strong
    # (its rival struck, whatever the wizard picked) and stopped at its
    # turned age — so both are settled BEFORE this re-roll, the sheet is
    # rolled at the turned age (and the picks laid on at it), and the key is
    # stamped after. Draws only from vampire:turned:{cid}. A mortal lord's
    # sheet is rolled exactly as before.
    from db.generator import strong_body, vampire_turned_age
    from db.vampire import is_vampire as _is_vampire, TURNED_AGE_KEY
    _lord_turned = None
    # BF 12-02 "None" in Buried truths (pp.no_secrets): the player chose NO
    # secret — fate's rolled hidden traits are cleared, so fate's vampirism
    # never turns him either.
    _no_secrets = bool(getattr(pp, "no_secrets", False))
    if not _no_secrets and _is_vampire(list(pp.hidden_traits) if pp.hidden_traits
                                       else list(player.hidden_traits or [])):
        player.physical_traits = strong_body(player.physical_traits)
        _lord_turned = vampire_turned_age(player.id, pp.age)
    _body_age = _lord_turned if _lord_turned is not None else pp.age
    from db.physique import roll_physique
    _player_sheet = roll_physique(
        player.id, player.gender, _body_age, player.physical_traits, visible_traits=player.visible_traits,
        religion_id=player.religion_id, roles=player.roles, is_noble=player.is_noble)
    # THE WIZARD'S APPEARANCE PICKS (appearance M4), right after the re-roll:
    # before the facial-hair stamp below (write-once — a picked beard survives
    # it; apply_picks itself overwrites the stamp roll_physique just made) and
    # before the harmoniser, which anchors his parents to what he chose. The
    # trait outranks the sheet: a pick his traits forbid is refused and said.
    if pp.appearance:
        from db.physique import apply_picks as _apply_picks
        _pick_traits = (list(player.physical_traits) + ["Vampire"]
                        if _lord_turned is not None else player.physical_traits)
        _refused = _apply_picks(_player_sheet, pp.appearance, player.gender, _body_age,
                                _pick_traits, cid=player.id)
        for _f, _v, _why in _refused:
            print(f"   * appearance pick {_f}={_v} refused: {_why}")
    if _lord_turned is not None:
        _player_sheet[TURNED_AGE_KEY] = int(_lord_turned)
        _player_sheet["eye_colour"] = _phys_taste._VAMPIRE_EYES_VALUE
        print(f"   * the lord is a vampire: Strong, his body stopped at "
              f"{_lord_turned}")
    player.physique = json.dumps(_player_sheet)
    if pp.hidden_traits:
        # Chosen secrets replace the roll — the player opted to spoil fate.
        player.hidden_traits = list(pp.hidden_traits)
    elif _no_secrets:
        player.hidden_traits = []
        # The same discard the 1-in-5 secretless souls get (_apply_enrichment
        # reads it; past_dealer never resets the player's).
        player.no_secret = True
    if pp.sexuality != "random":
        player.sexuality = pp.sexuality
        if not pp.hidden_traits and not _no_secrets:
            # FATE'S SECRETS FOLLOW THE CHOSEN SEXUALITY (drama arcs round 6).
            # The roll above read the sexuality fate dealt; the wizard's pick
            # replaced it. A scandal the chosen sexuality cannot hold goes
            # (_scandal_fits), and Against Nature is rolled again on the
            # lord's own stream for the sexuality he chose — no global draw.
            from db.generator import (_scandal_fits as _sf,
                                      roll_against_nature as _ran,
                                      AGAINST_NATURE as _AN)
            player.hidden_traits = [t for t in (player.hidden_traits or [])
                                    if _sf(t, player)]
            if _AN not in player.hidden_traits and _ran(player):
                player.hidden_traits.append(_AN)
    if pp.backstory:
        # Rides into the enrichment profile (_build_profile) so the LLM
        # grows the secret, goals and memories from the player's own seed.
        player.backstory_hint = pp.backstory
    wealth_mult = world_params.wealth_multiplier(pp.starting_wealth)
    player.realm_gold = int(player.realm_gold * wealth_mult)
    player.realm_military_strength = int(player.realm_military_strength * wealth_mult)
    player.gold = int(player.realm_gold * 0.05)
    player.military_strength = int(player.realm_military_strength * 0.05)
    player.first_name = player_first
    player.dynasty = player_dynasty_name
    realm.add(player, role="Player")

    # ---- Liege + anchor titles, shaped by the chosen ruler tier ------------
    # Invariant relied on downstream (seats, households, beds): the player
    # always holds an anchor County ("title_player") whose capital county
    # gets a Fortification. Higher tiers ADD a realm title on top.
    succession = "Agnatic-Cognatic Primogeniture"
    liege = None
    progress.report("souls", 2, "Breathing life into the court")

    if pp.ruler_tier == "Count":
        liege = generate_character("Liege (Duke)", 45, "Male", "Duke", is_noble=True, current_date=START_DATE)
        liege.religion_id = _realm_religion(pp)
        realm.add(liege, role="Liege")
        realm.add_title({
            "id": "title_player", "name": f"County of {pp.capital_name}", "tier": "Count",
            "gold": player.realm_gold, "military": player.realm_military_strength,
            "succession_law": succession, "holder_id": player.id,
            "de_jure_liege_id": "title_liege", "de_facto_liege_id": "title_liege",
        })
        realm.add_title({
            "id": "title_liege", "name": "Duchy of Valerius", "tier": "Duke",
            "gold": liege.realm_gold, "military": liege.realm_military_strength,
            "succession_law": succession, "holder_id": liege.id,
            "de_jure_liege_id": None, "de_facto_liege_id": None,
        })
    elif pp.ruler_tier == "Duke":
        liege = generate_character("Liege (King)", 50, "Male", "King", is_noble=True, current_date=START_DATE)
        liege.religion_id = _realm_religion(pp)
        realm.add(liege, role="Liege")
        realm.add_title({
            "id": "title_player", "name": f"County of {pp.capital_name}", "tier": "Count",
            "gold": player.realm_gold, "military": player.realm_military_strength,
            "succession_law": succession, "holder_id": player.id,
            "de_jure_liege_id": "title_player_realm", "de_facto_liege_id": "title_player_realm",
        })
        realm.add_title({
            "id": "title_player_realm", "name": f"Duchy of {pp.capital_name}", "tier": "Duke",
            "gold": int(player.realm_gold * 2), "military": int(player.realm_military_strength * 2),
            "succession_law": succession, "holder_id": player.id,
            "de_jure_liege_id": "title_liege", "de_facto_liege_id": "title_liege",
        })
        realm.add_title({
            "id": "title_liege", "name": "Kingdom of Valerius", "tier": "King",
            "gold": liege.realm_gold, "military": liege.realm_military_strength,
            "succession_law": succession, "holder_id": liege.id,
            "de_jure_liege_id": None, "de_facto_liege_id": None,
        })
    else:  # King — the player answers to no one; the court is theirs.
        realm.add_title({
            "id": "title_player", "name": f"County of {pp.capital_name}", "tier": "Count",
            "gold": player.realm_gold, "military": player.realm_military_strength,
            "succession_law": succession, "holder_id": player.id,
            "de_jure_liege_id": "title_player_realm", "de_facto_liege_id": "title_player_realm",
        })
        realm.add_title({
            "id": "title_player_realm", "name": f"Kingdom of {pp.capital_name}", "tier": "King",
            "gold": int(player.realm_gold * 4), "military": int(player.realm_military_strength * 4),
            "succession_law": succession, "holder_id": player.id,
            "de_jure_liege_id": None, "de_facto_liege_id": None,
        })

    # Blood tells: the looks/build/wits the LORD deliberately PICKED in the wizard
    # (physical traits + the intelligence axis) each have a 50% chance to surface
    # in a sibling too. Only wizard-picked traits inherit, never fate-rolled ones.
    _intel = {"Genius", "Intelligent", "Unintelligent", "Imbecile"}
    _inherit = list(pp.physical_traits or []) + [t for t in (pp.traits or []) if t in _intel]

    # The wizard's word, on the record: when a lord says "she was 20, I set 18",
    # this line settles whether the request carried it. It is what the forge
    # was TOLD, not what it rolled.
    print(f"[gen] wizard kin: preset={pp.family_preset} custom={pp.family_custom} "
          f"marital={pp.marital_status} spouse={pp.spouse} "
          f"household={pp.household}", flush=True)
    # THE LORD'S TASTES (appearance M5): forge-time preferences only — the
    # player still holds no attraction edges. Blank = {} = today's code. Read
    # by the three lover picks and the secret partner, and they shape the
    # wives and concubines generate_family makes for him.
    # A taste the wizard left to the die is 'random' here: fate picks it NOW,
    # on its own seeded stream (the world's seed, else the lord's id), and the
    # picked value binds exactly as a chosen one (user, 2026-09-30). A key the
    # wizard left at "No preference" is absent and stays absent.
    from db.physique import normalise_tastes as _normalise_tastes
    from db.physique import resolve_tastes as _resolve_tastes
    _asked_tastes = getattr(pp, "tastes", None) or {}
    # The wizard's "Past loves" (fate | lovers | none), read by the lover passes.
    realm.romantic_past = getattr(pp, "romantic_past", "fate") or "fate"
    # The secrets the player CHOSE in the wizard (not the ones fate rolls onto
    # the lord): only these bend his tastes or make a partner fit (Carbon 11-22).
    realm.player_chosen_secrets = set(getattr(pp, "hidden_traits", None) or [])
    realm.player_tastes = _normalise_tastes(_resolve_tastes(
        _asked_tastes, params.seed if params.seed is not None else player.id, player.age))
    if realm.player_tastes:
        _fated = sorted(k for k, v in _asked_tastes.items()
                        if isinstance(v, str) and v.strip().lower() == "random")
        print(f"[gen] the lord's tastes: {realm.player_tastes}"
              + (f" (fate's pick: {', '.join(_fated)})" if _fated else ""), flush=True)
    generate_family(realm, player, is_liege_family=False,
                    preset=pp.family_preset,
                    marital_status=None if pp.marital_status == "random" else pp.marital_status,
                    custom=pp.family_custom or None,
                    spouse_custom=pp.spouse or None,
                    inherit_traits=_inherit,
                    household=pp.household or None,
                    tastes=realm.player_tastes or None)
    if liege is not None:
        generate_family(realm, liege, is_liege_family=True)
        generate_court(realm, liege)
    # The council IS the ruler's own (CK3 rule): the player ALWAYS keeps their
    # own officers — the liege's court above is the liege's, not the player's.
    # Other rulers' councils are minted lazily (council_engine.ensure_council).
    generate_court(realm, player)
    
    # Process Secret Religions — catalog-driven: heretics inside Christendom
    # keep the Bogomil light; elsewhere they keep whatever their church damns.
    for entry in realm.characters:
        c = entry["char"]
        if "Cynical" in c.visible_traits:
            c.secret_religion_id = "rel_atheism"
        elif "Heretic" in c.visible_traits or "Heretic" in c.hidden_traits:
            c.secret_religion_id = religion_catalog.heretic_secret_faith(
                c.religion_id, c.id)
    # The player's own pick from the wizard (P6: a faith kept in secret under
    # the public one) wins over the dice; validated by world_params.
    if getattr(pp, "secret_religion_id", ""):
        player.secret_religion_id = pp.secret_religion_id

    # THE BEARD. Every soul now has his PUBLIC faith (Realm.add) and his final
    # roles (generate_court seats kin on the council), so each man's facial
    # hair is stamped here — BEFORE enrichment reads describe_physique as
    # canon, and long before any portrait. Write once: a sheet already
    # carrying one (the player's) keeps it. secret_religion_id is never read.
    from db import physique as _physique_beard
    for entry in realm.characters:
        c = entry["char"]
        c.physique = _physique_beard.stamp_facial_hair_json(
            getattr(c, "physique", "") or "", c.id, c.gender, c.age,
            c.religion_id, list(c.roles or []), c.is_noble)

    # THE SKIN LINE (physique.py): colouring runs in families. Every family
    # and every parent link exists by now (generate_family / generate_court
    # above), and nothing has read the sheet yet — the attraction matrices
    # (taste.py reads complexion and hair) and the enrichment prose below both
    # do. Every sheet is rolled on its own, and the player BEFORE his parents,
    # so it has to be a post-pass rather than a roll-time rule.
    # IDENTICAL TWINS first (wg-tweaks T4): the followers are flagged and
    # locked to their anchors, so this pass and every later one keep them so.
    try:
        _ident = mark_identical_twins(realm, player.id)
        if _ident:
            print(f"   * identical twins: {len(_ident)} follower(s) locked to an anchor")
    except Exception as _twin_exc:
        print(f"[physique] identical twins skipped: {_twin_exc}")
    try:
        _skin_n = harmonise_gen_skin(realm)
        print(f"   * skin lines settled: {_skin_n} sheets")
    except Exception as _skin_exc:
        print(f"[physique] gen-time skin lines skipped: {_skin_exc}")
    # Lock blood-red eyes on every world-gen Vampire (player and NPC) after
    # skin/family harmonisation and before enrichment reads the physique line.
    for entry in realm.characters:
        c = entry["char"]
        c.physique = _phys_taste.stamp_vampire_eyes_json(
            getattr(c, "physique", "") or "", getattr(c, "hidden_traits", None))

    # 5. Programmatic Unique Naming & Dynasty Mapping (Pass 1)
    # The player's name and dynasty came from the wizard (or a random draw at
    # the top of run_pipeline) and are FINAL — this pass must skip them.
    print("\nAssigning unique historical names and dynasties programmatically...")
    male_pool = random.sample(world_params.MALE_NAMES, len(world_params.MALE_NAMES))
    female_pool = random.sample(world_params.FEMALE_NAMES, len(world_params.FEMALE_NAMES))
    court_dynasties = random.sample(world_params.DYNASTIES, len(world_params.DYNASTIES))
    court_peasant_surnames = random.sample(world_params.PEASANT_SURNAMES, len(world_params.PEASANT_SURNAMES))

    # Don't hand the player's first name to an NPC in the same court.
    if player.first_name in male_pool:
        male_pool.remove(player.first_name)
    if player.first_name in female_pool:
        female_pool.remove(player.first_name)

    player_dynasty = player.dynasty
    # The liege's house rolls like any other court's, never the player's own
    # (user, 2026-10-19: "de Valerius" in every world). Only a "de X"/"of X"
    # house: generate_rulers._house_of seats the liege's kin by that particle,
    # and a "MacAlpin" liege would scatter his family across the villages.
    if player_dynasty in court_dynasties:
        court_dynasties.remove(player_dynasty)
    _seatable = [d for d in court_dynasties if d.startswith(("de ", "of "))]
    liege_dynasty = _seatable[-1] if _seatable else "de Valerius"
    if liege_dynasty in court_dynasties:
        court_dynasties.remove(liege_dynasty)

    # One soul through the naming pass. A function (not a loop body) so a soul
    # minted AFTER this pass — the lover's child (db/lover_child.py) — is named
    # by this very path, from the same pools, and not by a second name source.
    def _name_entry(entry):
        char = entry["char"]
        role = entry["role"]
        relation = entry["relation"]
        relative_to = entry["relative_to"]

        # Initialize opinion dictionaries
        char.opinions = {}
        char.attractions = {}
        char.trusts = {}
        char.fears = {}
        char.esteems = {}   # cid -> (score, reproach, admires, rolled) — soul M3 / esteem flags

        if role == "Player":
            return  # name, dynasty and title prefix already final

        # Determine Dynasty / Peasant Surname
        dyn = ""
        is_player_kin = (relation in ["Father", "Mother", "Spouse", "Sibling", "Child"] and relative_to and (relative_to.id == player.id or getattr(relative_to, "dynasty", "") == player_dynasty))
        is_liege_kin = (role == "Liege") or (relation in ["Father", "Mother", "Spouse", "Sibling", "Child"] and relative_to and liege is not None and (relative_to.id == liege.id or getattr(relative_to, "dynasty", "") == liege_dynasty))

        if is_player_kin:
            dyn = player_dynasty
        elif is_liege_kin:
            dyn = liege_dynasty
        elif relation in ["Father", "Mother", "Spouse", "Sibling", "Child"] and relative_to and getattr(relative_to, "dynasty", ""):
            # Propagate family surname to relative members
            dyn = relative_to.dynasty
        elif char.is_noble:
            dyn = court_dynasties.pop()
        else:
            dyn = court_peasant_surnames.pop()

        char.dynasty = dyn

        # Assign gender-correct first name (a wizard-chosen one — the
        # player's consort — is kept; the pass only supplies the dynasty)
        if getattr(char, "preset_first_name", None):
            first_name = char.preset_first_name
            if first_name in male_pool: male_pool.remove(first_name)
            if first_name in female_pool: female_pool.remove(first_name)
        else:
            first_name = male_pool.pop() if char.gender == "Male" else female_pool.pop()

        if dyn:
            char.name = f"{first_name} {dyn}"
        else:
            char.name = first_name

        # Add Title Prefix for holders (gender-correct, tier-correct)
        if role == "Liege":
            style = world_params.TIER_STYLE[char.title_tier][0 if char.gender == "Male" else 1]
            char.name = f"{style} {char.name}"

    for entry in realm.characters:
        _name_entry(entry)

    progress.report("bonds", 3, "Weighing every opinion at court")
    # 6. In-Memory Relationships Calculation (Pass 2)
    print("Calculating relationship matrices in memory...")
    # Gen-dead souls (custom dead parents) are left out of the living web —
    # the kin MAP below still reads the full realm, so siblings remain
    # closely-related THROUGH a dead parent for the incest law.
    chars = [e["char"] for e in realm.characters
             if not getattr(e["char"], "gen_dead", False)]
    parent_map = build_close_kin_map(realm)
    # EVERY WIFE, NOT THE LAST ONE (2026-09-03). This was a 1:1 dict, so a
    # lord with several wives kept only the LAST as his spouse: the earlier
    # wives lost the spouse baseline in opinion, trust and attraction and came
    # out of the web with `relation: None`. A set of ORDERED PAIRS holds a
    # whole household of marriages.
    spouse_pairs = set()
    for entry in realm.characters:
        if entry["relation"] == "Spouse" and entry["relative_to"]:
            _sa, _sb = entry["char"].id, entry["relative_to"].id
            spouse_pairs.add((_sa, _sb))
            spouse_pairs.add((_sb, _sa))

    def is_closely_related(id_a, id_b):
        return closely_related(parent_map, id_a, id_b)

    # WHO HAS MET WHOM, BEFORE THERE IS A GRAPH TO ASK. Every bond written
    # below — and every bond word the enrichment payload deals — is gated on
    # this set, because opinion and attraction alone once made the player six
    # rivals and two lovers among strangers he had never seen (Earth 12).
    realm.gen_met = build_gen_met(realm, parent_map, spouse_pairs, player.id)
    realm.gen_met_extra = []
    print(f"   * acquaintance at the forge: {len(realm.gen_met)} pairs have met")

    # One ordered pair through the matrices: A's scores toward B, stored on A,
    # and A's enrichment row about B. A function (not a loop body) so a soul
    # minted after this pass — the lover's child — takes exactly these rolls.
    def _pair_row(char_a, char_b):
        is_family = is_closely_related(char_a.id, char_b.id)
        is_spouse = (char_a.id, char_b.id) in spouse_pairs

        # Esteem first (soul M3): its verdict feeds opinion AND the
        # admiration branch tugs attraction, so one roll serves all.
        est, reproach, admired, op_delta = calculate_esteem(char_a, char_b)
        # `esteem=` is the flag's opinion term now (plain esteem no longer
        # feeds opinion). `rolled` latches the shortfall poles so play never
        # re-rolls a seeded admirer on the same pole (U4).
        rolled = ",".join(rolled_poles(getattr(char_a, "values", []) or [],
                                       getattr(char_a, "visible_traits", []) or [],
                                       getattr(char_b, "visible_traits", []) or []))
        op = calculate_opinion(char_a, char_b, is_family or is_spouse,
                               esteem=op_delta)
        attr, mask = calculate_attraction(char_a, char_b, is_family,
                                          is_spouse, admiration=admired)
        tr = calculate_trust(char_a, char_b, is_family or is_spouse)
        fr = calculate_fear(char_a, char_b)

        # Store calculated values in-memory. Attraction stores the MASKED
        # score — the raw value's only difference is around the under-16,
        # where romance must not exist for any downstream consumer.
        char_a.opinions[char_b.id] = op
        char_a.attractions[char_b.id] = mask
        char_a.trusts[char_b.id] = tr
        char_a.fears[char_b.id] = fr
        char_a.esteems[char_b.id] = (est, reproach, bool(admired), rolled)

        # THE THREE BOND FLAGS ARE NOT SET HERE ANY MORE. They are dealt
        # in the second pass below, once the cross-court fallback has had
        # its say about who the player has met — a bond word in the
        # enrichment payload must never name a stranger.

        rel_type = None
        if is_spouse: rel_type = "Spouse"
        elif is_family:
            rel_type = "Family"
            for entry in realm.characters:
                if entry["char"].id == char_b.id and entry["relative_to"] == char_a:
                    rel_type = entry["relation"]

        return {
            "char": char_b,
            "opinion": op,
            "attraction": mask,
            "trust": tr,
            "fear": fr,
            "is_rival": False,
            "is_friend": False,
            "is_crush": False,
            "met": False,
            "relation": rel_type
        }

    relationships_map = {}
    for char_a in chars:
        if char_a.id == player.id:
            continue
        relationships_map[char_a.id] = []
        for char_b in chars:
            if char_a.id == char_b.id: continue
            relationships_map[char_a.id].append(_pair_row(char_a, char_b))

    # ---- THE LORD'S CIRCLE, CHOSEN BEFORE ANYONE IS WRITTEN ---------------
    #
    # The met-gate above is honest but it can be barren: the player's own
    # court is a handful of officers and his own kin, and if none of them
    # crosses +/-80 he wakes with no lover, no rival and no friend at all.
    # Rather than loosen the gate, `assign_player_bonds` CHOOSES the circle —
    # his own hall first, then the other court, every pick declared MET — and
    # records it, so the tier pass below can force those souls eager and the
    # intro can paint them. The writers in `insert_into_db` then work from
    # the record instead of re-deriving it.
    # A few of the unmet adults of his own keep are known to him at the start
    # (user, 2026-10-18) — BEFORE the circle, so an acquaintance is a candidate
    # for it like any soul he has met. `insert_into_db` writes them (met, named,
    # eager); see sprinkle_lord_acquaintances.
    try:
        sprinkle_lord_acquaintances(realm, player, chars)
    except Exception as _spk:
        realm.gen_lord_acquaintances = []
        print(f"[bonds] the lord's acquaintances skipped: {_spk}")
    try:
        _pb = assign_player_bonds(realm, player, chars, relationships_map)
        if _pb:
            print(f"   * the lord's circle: {len(_pb)} bond(s) chosen at the forge")
    except Exception as _pbx:
        realm.player_bonds = getattr(realm, "player_bonds", None) or []
        print(f"[bonds] the lord's circle skipped: {_pbx}")

    # A SOUL MINTED AFTER THE PASSES ABOVE — the servant lover, the lover's
    # child — is run through each of them here, in the pipeline's own order
    # (E7): faith, beard, the harmoniser, the naming pass, the living web, the
    # kin map, the acquaintance set, the relationship matrices. `web_seed` is
    # the soul's own stream for its matrix rows; the global rng is restored
    # after, so every later roll in the forge is the one it would have been.
    def _settle_late_soul(soul, web_seed, label):
        entry = next(e for e in realm.characters if e["char"] is soul)
        # The secret faiths pass.
        if "Cynical" in soul.visible_traits:
            soul.secret_religion_id = "rel_atheism"
        elif "Heretic" in soul.visible_traits or "Heretic" in soul.hidden_traits:
            soul.secret_religion_id = religion_catalog.heretic_secret_faith(
                soul.religion_id, soul.id)
        # The beard (write once, from his public faith and roles).
        soul.physique = _physique_beard.stamp_facial_hair_json(
            getattr(soul, "physique", "") or "", soul.id, soul.gender,
            soul.age, soul.religion_id, list(soul.roles or []), soul.is_noble)
        # The harmoniser, over the WHOLE realm again: it is idempotent (every
        # sheet restarts from its rolled values — physique.harmonise_sheets),
        # so the others come out as they were and the soul is settled from
        # its parents (if it has any), exactly as a family child is.
        try:
            _n = harmonise_gen_skin(realm)
            print(f"   * skin lines re-settled for {label}: {_n} sheet(s)")
        except Exception as _lcs_exc:
            print(f"[physique] {label} skin line skipped: {_lcs_exc}")
        # The naming pass (same pools, same dynasty rule, same dicts).
        _name_entry(entry)
        # The living web, the kin map (in place: is_closely_related reads it)
        # and who has met whom.
        chars.append(soul)
        parent_map.clear()
        parent_map.update(build_close_kin_map(realm))
        realm.gen_met |= build_gen_met(realm, parent_map, spouse_pairs, player.id)
        _state = random.getstate()
        try:
            random.seed(web_seed)
            relationships_map[soul.id] = [
                _pair_row(soul, o) for o in chars if o is not soul]
            for o in chars:
                if o is soul or o.id == player.id:
                    continue
                relationships_map.setdefault(o.id, []).append(_pair_row(o, soul))
        finally:
            random.setstate(_state)

    def _unsettle_late_soul(gone):
        """A half-settled soul is worse than none: take it back out of every
        structure it may have reached."""
        realm.characters[:] = [e for e in realm.characters if e["char"] is not gone]
        chars[:] = [c for c in chars if c is not gone]
        relationships_map.pop(gone.id, None)
        for _rows in relationships_map.values():
            _rows[:] = [r for r in _rows if r["char"] is not gone]
        parent_map.clear()
        parent_map.update(build_close_kin_map(realm))
        realm.gen_met = {p for p in realm.gen_met if gone.id not in p}

    # ---- THE SERVANT LOVER (user, 2026-09-30) -----------------------------
    # Right after the lord's circle and BEFORE the lover's child, so a servant
    # lover is in `realm.player_bonds` for it (assign_servant_lovers).
    try:
        assign_servant_lovers(
            realm, player, relationships_map,
            settle=lambda s, seed: _settle_late_soul(s, seed, "the servant lover"),
            unsettle=_unsettle_late_soul)
    except Exception as _slx:
        import traceback as _sl_tb
        _sl_tb.print_exc()
        print(f"[bonds] the servant lover skipped: {_slx}")

    # ---- THE LOVER'S CHILD (the wizard book, B2; db/lover_child.py) --------
    # Here, once the lord's lover is chosen — never inside generate_family,
    # whose rolls GOLDEN_D9 pins. The child arrives AFTER every pass a family
    # child went through above, so `_settle_lover_child` runs this one soul
    # through each of them in the pipeline's own order (E7): faith, beard,
    # the harmoniser, the naming pass, the living web, the kin map, the
    # acquaintance set, the relationship matrices. The bond flags, the court
    # bonds, the tier pass, enrichment and injection below then take it like
    # any other child of the house.
    _concubine_pairs = {frozenset((e["char"].id, e["relative_to"].id))
                        for e in realm.characters
                        if e["relation"] == "Concubine" and e["relative_to"]}

    def _lc_related(a_id, b_id):
        return (is_closely_related(a_id, b_id)
                or (a_id, b_id) in spouse_pairs
                or frozenset((a_id, b_id)) in _concubine_pairs)

    def _settle_lover_child(child):
        # The relationship matrices on the child's own stream (as always).
        _settle_late_soul(child, f"lover_child:web:{player.id}", "the lover's child")

    # ---- "START WITH LOVERS" (the wizard's Past loves, user D5) -----------
    # After the servant lover and BEFORE the incest pre-deal, the lover's
    # child, the bond flags, the partner pass and the eager tier, so each of
    # them sees this lover in `realm.player_bonds`. Fate stays as it was.
    if getattr(realm, "romantic_past", "fate") == "lovers":
        try:
            start_with_lover(realm, player, chars, relationships_map, _lc_related)
        except Exception as _swx:
            import traceback as _sw_tb
            _sw_tb.print_exc()
            print(f"[lover] Start with lovers skipped: {_swx}")

    # His Incestuous partner first, when a SECRET lover's child is coming: she
    # is an eligible other parent of it (deal_lord_incest_first; a no-op in
    # every other world). The full pass below records the pair in its place.
    _sp_predealt = set()
    try:
        _sp_predealt = deal_lord_incest_first(
            realm, player, pp, parent_map, spouse_pairs, relationships_map)
    except Exception as _spx0:
        print(f"[secrets] the lord's early incest deal skipped: {_spx0}")

    _lc = None
    try:
        _lc = _lover_child.assign_lover_child(
            realm, player, pp, parent_links=_gen_parent_links(realm),
            related=_lc_related, gap_days=BIRTH_GAP_DAYS, start=START_DATE,
            force_lover=lambda ok: force_player_lover(
                realm, player, chars, relationships_map, ok),
            wedded=lambda a, b: ((a, b) in spouse_pairs
                                 or frozenset((a, b)) in _concubine_pairs))
        if _lc:
            _lc_child, _lc_lover, _lc_secret = _lc
            _settle_lover_child(_lc_child)
            if _lc_secret:
                _lover_child.mark_secret(player, _lc_lover, _lc_child,
                                         parent_links=_gen_parent_links(realm),
                                         realm=realm)
            anchor_wizard_lover(player, _lc_lover, _lc_child)
            print(f"   * the lover's child: {_lc_child.name}, by {_lc_lover.name}")
    except Exception as _lcx:
        import traceback as _lc_tb
        _lc_tb.print_exc()
        print(f"[lover_child] the lover's child skipped: {_lcx}")
        if _lc:
            # A half-settled soul is worse than none: take the child back out
            # of every structure it may have reached.
            _gone = _lc[0]
            realm.characters[:] = [e for e in realm.characters if e["char"] is not _gone]
            chars[:] = [c for c in chars if c is not _gone]
            relationships_map.pop(_gone.id, None)
            for _rows in relationships_map.values():
                _rows[:] = [r for r in _rows if r["char"] is not _gone]
            parent_map.clear()
            parent_map.update(build_close_kin_map(realm))
            realm.gen_met = {p for p in realm.gen_met if _gone.id not in p}
            for _o in (player, _lc[1]):
                if hasattr(_o, "secret_child"):
                    del _o.secret_child

    # ---- AND HIS COURT'S OWN REACH ACROSS THE REALM -----------------------
    # Nobody in the player's household had ever met a soul of another court
    # except by marriage. One friend or rival abroad each, six in the realm;
    # the foreign half stays thin. Runs AFTER the lord's own so his picks are
    # already spoken for.
    try:
        _cb = assign_court_bonds(realm, player, chars)
        if _cb:
            print(f"   * {len(_cb)} cross-court bond(s) among the lord's people")
    except Exception as _cbx:
        realm.court_bonds = getattr(realm, "court_bonds", None) or []
        print(f"[bonds] cross-court court bonds skipped: {_cbx}")

    # ---- THE BOND FLAGS, NOW THAT ACQUAINTANCE IS SETTLED -----------------
    # The scores stay exactly as rolled — OPINION_OF and ATTRACTION_TO are
    # written from them unchanged. Only the WORDS are gated: `_build_profile`
    # deals is_rival/is_friend/is_crush into the enrichment payload, and a
    # payload that calls a stranger a rival is where the unmet bonds got
    # their prose long before the graph got its edges.
    for _row_owner, _rows in relationships_map.items():
        for _row in _rows:
            _row_met = frozenset((_row_owner, _row["char"].id)) in realm.gen_met
            _row["met"] = _row_met
            _row["is_rival"] = _row_met and _row["opinion"] < -80
            _row["is_friend"] = _row_met and _row["opinion"] > 80
            _row["is_crush"] = _row_met and _row["attraction"] > 60

    # THE RECORD SURVIVES THE PASS ABOVE. `assign_player_bonds` sets these
    # same three flags for the souls it chose, and the loop just ran would
    # have wiped every one of them: its floors are +/-80 and a forced bond
    # may stand at +/-50. Re-applied here rather than moved, because the
    # sweep must still gate every OTHER pair on acquaintance.
    for _pb_cid, _pb_kind, _pb_name in (getattr(realm, "player_bonds", None) or []):
        _set_player_bond_flag(relationships_map, _pb_cid, player.id, _pb_kind)

    # ---- A two-way scandal gets its second soul, BEFORE the model writes --
    # Enrichment is what puts the secret into words, so the partner has to be
    # chosen before it runs. It also has to run after the matrices above: the
    # pass picks the warmest candidate, and `char.attractions` is what warm
    # means.
    try:
        _sp_pairs, _sp_dropped = assign_secret_partners(
            realm, parent_map, spouse_pairs, player_id=player.id,
            relationships_map=relationships_map, predealt=_sp_predealt,
            defer_npc_adulterer=True)
        if _sp_pairs:
            print(f"   * {len(_sp_pairs)} two-way secret(s) given both souls")
        for _nm, _tr in _sp_dropped:
            print(f"      * {_tr} dropped from {_nm}: no eligible second soul")
    except Exception as _spx:
        print(f"[secrets] partner pass skipped: {_spx}")

    # "START WITH LOVERS", SECOND LOOK (Neon 11-22): start_with_lover stood
    # aside for a two-way secret the lord chose; if that secret found nobody
    # (dropped above) he still begins with a lover, as the wizard promised.
    if (getattr(realm, "romantic_past", "fate") == "lovers"
            and not getattr(player, "secret_partner", None)
            and not any(k == "lover" for _c, k, _n in (getattr(realm, "player_bonds", None) or []))):
        try:
            start_with_lover(realm, player, chars, relationships_map, _lc_related,
                             secrets_settled=True)
        except Exception as _swx2:
            print(f"[lover] Start with lovers (after the secrets) skipped: {_swx2}")

    # ---- THE SECRET PAST (db/past_dealer.py; drama arcs Stage S) ----------
    # Right after the partner pass and BEFORE the opening hook and enrichment:
    # the past of an Adulterer with no live second soul, the crime traits and
    # the bastards of NPC adulteries are dealt as real deeds-to-be with real
    # parties and years, so enrichment can be told the one it tells
    # (`secret_deed`). Over realm.characters only — all that exists now
    # (Argon finding 1). Its own seeded streams; never the global one,
    # attractions, opinions, gen_met or secret_pairs (Argon finding 3). A
    # bastard is settled through _settle_late_soul exactly as the lover's
    # child is.
    try:
        from db import past_dealer as _past
        _past_sum = _past.deal(
            realm, player.id,
            related=lambda a, b: closely_related(parent_map, a, b),
            mutual=_mutual_sexuality,
            parent_links=lambda: _gen_parent_links(realm),
            court_of=_root_anchor_map(realm, player.id),
            start=START_DATE, gap_days=BIRTH_GAP_DAYS,
            settle=lambda s, seed: _settle_late_soul(s, seed, "a bastard"),
            unsettle=_unsettle_late_soul)
        print(f"   * the secret past: {_past_sum}")
    except Exception as _pdx:
        import traceback as _pd_tb
        _pd_tb.print_exc()
        print(f"[past] the secret past skipped: {_pdx}")
        # The partner pass kept these Adulterers for the dealer: with no
        # dealer, they lose the trait exactly as they always did.
        for _e in realm.characters:
            if _e["char"].id in (getattr(realm, "adulterer_pending", None) or ()):
                _e["char"].hidden_traits = [
                    t for t in (_e["char"].hidden_traits or []) if t != "Adulterer"]
        realm.adulterer_pending = []

    # ---- THE OPENING HOOK (db/opening_hook.py) ----------------------------
    # A feud on the lord's council, or a scandal exposed in his hall, chosen
    # from souls that already exist. AFTER the pass above (an exposure is one
    # of the pairs it dealt) and BEFORE enrichment (a forced feud must reach
    # the payload's rival flags, or the prose calls them acquaintances while
    # the graph calls them rivals). Every draw is on its own seeded stream:
    # no other soul's roll moves -- and a pair the NPC-lover pass could pick is
    # never the forced feud (that pass's own pair rule, npc_lover_pair_ok, is
    # handed in as the test), so the forced opinions cannot change what that
    # pass gives the shared stream. A world with no hook keeps the county line.
    try:
        from db import opening_hook as _oh
        realm.wizard_params = params
        _oh.choose(realm, player, spouse_pairs, _council_titles(), relationships_map,
                   npc_lover_pair_ok)
    except Exception as _ohx:
        realm.opening_hook = None
        print(f"[opening] hook skipped: {_ohx}")

    # ---- World geometry on the CPU while the GPU enriches souls -----------
    # Map carving, terrain painting, titles and town-founding never touch the
    # realm's characters; enrichment is HTTP/GPU-bound and barely holds the
    # GIL. Running the two lanes concurrently roughly halves genesis time.
    world_box = {}

    def _build_world_lane():
        try:
            world_box["world"] = build_world(realm, params, progress)
        except Exception as e:
            world_box["error"] = e
            print(f"World geometry lane failed: {e}")

    world_thread = threading.Thread(target=_build_world_lane, name="worldgen-geometry", daemon=True)
    world_thread.start()

    # 7. Resilient 5-Character Batch AI Enrichment (Pass 3)
    client = None
    try:
        if not params.enrich:
            raise RuntimeError("enrichment disabled by params (enrich=false)")
        print("\nStarting local llama-server for Turn 0 AI Character Enrichment...")
        progress.report("enrich", 4, "Waking the mind engine")
        client = ensure_ai_server()
               # Dedicated Adult System Prompt (standard mature setting)
        adult_system_prompt = _build_system_prompt(False)

        child_system_prompt = _build_system_prompt(True)

        individual_adult_system = _build_individual_system_prompt(False)

        individual_child_system = _build_individual_system_prompt(True)

        # WHO IS WRITTEN NOW, AND WHO WAITS (db/enrich_tier.py).
        #
        # Genesis used to enrich every soul in realm.characters, which meant the
        # LIEGE's whole household and court — his parents, his consort, his
        # siblings, his children, his chancellor, his jester — were more than
        # HALF the LLM bill of every new world. The player may never stand in a
        # room with any of them, and _mark_lord_intro had already ruled that the
        # liege's officers hold no shared memory with the lord: they were paying
        # full price for prose the intro does not draw.
        #
        # They are still GENERATED whole here — kin edges, faith, seat, traits,
        # body, bonds — and left thin, to be written in one batch when the
        # player nears their roof (enrichment_warm.warm_fort). Only the cast
        # the intro actually draws is written now.
        for _e in realm.characters:
            _e["char"].enrich_tier = enrich_tier.tier_for_entry(_e, player.id)

        # EVERY SOUL THE LORD IS BONDED TO IS WRITTEN NOW. `assign_player_bonds`
        # above hands him a lover, a rival or a friend — from his own hall or
        # out of the other household — and neither is guaranteed to be kin or
        # council, which is all `tier_for_entry` knows about. Left thin they
        # would stand in his intro with no prose at all. This must sit AFTER
        # tier_for_entry (it is an override, and an override written first is
        # simply overwritten) and BEFORE the `_living` filter, which is what
        # reads the tier. A foreign pick gets no `_lord_relation`: they are no
        # kin of his and no officer of his.
        #
        # The COURT bonds are deliberately NOT here: the foreign half of one
        # of those stays thin by design (an in-law's shape, a connection
        # rather than a sheet).
        _eager_bond_ids = lord_circle_eager_ids(realm, player.id)
        # AND EVERY SOUL THE OPENING HOOK NAMES (db/opening_hook.py): a soul
        # the first council is asked to deal with must have a written sheet,
        # or "What they hide" has no secret text to open on.
        from db import opening_hook as _oh_eager
        _eager_bond_ids |= set(_oh_eager.cast_ids(realm))
        for _e in realm.characters:
            if _e["char"].id in _eager_bond_ids:
                _e["char"].enrich_tier = enrich_tier.TIER_EAGER

        # The gen-dead get no enrichment: no bio, no memories, no LLM spend —
        # they exist as lineage and a family-tree entry, nothing more.
        # Infants (under INFANT_AGE) get no personality or enrichment until age 2.
        _living = [c for c in realm.characters
                   if not getattr(c["char"], "gen_dead", False)
                   and c["char"].enrich_tier == enrich_tier.TIER_EAGER
                   and not is_infant(c["char"].age)]
        # Marks exactly the souls this pass is about to ATTEMPT, so injection
        # can tell "the model wrote nothing for them" apart from "they were
        # never sent" (the gen-dead, the shadow cast minted afterwards).
        for _e in _living:
            _e["char"]._enrich_attempted = True
        _waiting = sum(1 for c in realm.characters
                       if getattr(c["char"], "enrich_tier", 0) != enrich_tier.TIER_EAGER)
        if _waiting:
            print(f"   * {_waiting} souls generated but left thin — the liege's "
                  f"household and court are written when the player nears them")
        children_chars = [c for c in _living if c["char"].age < 13]
        adult_chars = [c for c in _living if c["char"].age >= 13]

        groups = []
        if children_chars:
            print(f"\n============================================================\n"
                  f"BATCH-ENRICHING {len(children_chars)} CHILD CHARACTERS (Age < 13) WITH TAILORED CHILDHOOD SCHEMES...\n"
                  f"============================================================")
            groups.append((children_chars, child_system_prompt,
                           individual_child_system, CHILD_FIELD_RULES, True))

        if adult_chars:
            print(f"\n============================================================\n"
                  f"BATCH-ENRICHING {len(adult_chars)} ADULT CHARACTERS (Age >= 13) WITH MATURE MEDIEVAL NARRATIVES...\n"
                  f"============================================================")
            groups.append((adult_chars, adult_system_prompt,
                           individual_adult_system, ADULT_FIELD_RULES, False))

        # Flag the player's intro cast. Enrichment no longer writes their shared
        # memory — db/memory_gen.py does — but the tag is what that call reads.
        _mark_lord_intro(realm, player)
        _mark_twin_notes(realm)

        # One work queue for every batch, decoded across the llama slots.
        enrich_groups_concurrent(
            client, groups, relationships_map, progress,
            span=(12, 32), batch_size=1, max_workers=_llm_slot_count())

    except Exception as e:
        print(f"Could not connect to or boot AI server: {e}. Skipping enrichment.")

    # THE LOVER'S CHILD, KEPT SECRET — AFTER Pass 3 (the wizard book, E9): the
    # "Secret Child" token and one MORE entry on each parent's secret list,
    # appended to what the enrichment wrote (never before it, never instead).
    # Without a model the entry is a plain sentence of fact.
    try:
        _lover_child.write_secret_entries(realm, client)
    except Exception as _lcw:
        print(f"[lover_child] secret entries skipped: {_lcw}")
    # THE SECRET PAST'S OTHER DEEDS (db/past_dealer): every dealt item a
    # soul's list does not carry yet — the souls left thin, a forge without
    # the model, an item that is not the soul's chosen secret — joins it as
    # its plain narration, so every dealt deed reaches the graph through the
    # one secret door (insert_into_db -> secret_store.write).
    try:
        from db import past_dealer as _past_w
        _n_past = _past_w.write_secret_entries(realm)
        if _n_past:
            print(f"   * {_n_past} past deed(s) staged with their plain words")
    except Exception as _pdw:
        print(f"[past] secret entries skipped: {_pdw}")

    # Meet the geometry lane. If it died, the world is unbuildable — fail
    # loudly so the wizard shows the error instead of a silent stall.
    world_thread.join()
    if "error" in world_box:
        raise world_box["error"]

    insert_into_db(realm, client, params=params, progress=progress, world=world_box["world"])

    print("\n--- FINAL GENERATED REALM ---")
    for entry in realm.characters:
        c = entry["char"]
        desc = ""
        if entry["role"]: desc += f"[{entry['role']}] "
        if entry["relation"]: desc += f"[{entry['relation']} of {entry['relative_to'].name if entry['relative_to'] else ''}] "
        
        roles_str = f" | Roles: {c.roles}" if c.roles else ""
        rel_name = realm.get_religion(c.religion_id)["name"]
        sec_name = f" (Secret: {realm.get_religion(c.secret_religion_id)['name']})" if c.secret_religion_id else ""
        print(f"{desc.ljust(45)} {c.name.ljust(25)} | DOB: {str(c.dob).ljust(10)} | Rel: {rel_name}{sec_name} {roles_str}")

def _finalize_meta(world_dir, status):
    """Flip meta.json status — the CHILD owns the terminal state so a server
    restart mid-generation can't strand a world as 'generating'."""
    meta_path = os.path.join(world_dir, "meta.json")
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        meta["status"] = status
        tmp = meta_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
        os.replace(tmp, meta_path)
    except Exception as e:
        print(f"Could not finalize meta.json: {e}")


def main():
    import argparse
    from db.gen_progress import ProgressReporter, NullReporter

    ap = argparse.ArgumentParser(description="Turn 0 world generation")
    ap.add_argument("--params", help="path to a wizard-params JSON; also runs the exporter and writes gen progress")
    args = ap.parse_args()

    if not args.params:
        # Historical dev behaviour (run_generation.bat): default world,
        # exporter run separately, no progress file.
        run_pipeline()
        return

    params = world_params.WorldGenParams.load(args.params)
    world_dir = os.environ.get("SOVEREIGN_WORLD_DIR") or world_paths.world_dir()
    reporter = ProgressReporter(os.path.join(world_dir, "gen", "progress.json")) if world_dir else NullReporter()
    try:
        run_pipeline(params, reporter)
        # realm_dump.json is a dev artifact (legacy Godot visualizer, scratch
        # scripts) — ~17k nodes of indent=2 JSON nothing reads at runtime.
        # Opt back in with SOVEREIGN_EXPORT_DUMP=1; run_generation.bat is
        # unaffected (it invokes exporter.py itself).
        if os.environ.get("SOVEREIGN_EXPORT_DUMP") == "1":
            reporter.report("export", 99, "Chronicling the realm")
            from db.exporter import export_db
            export_db(world_dir)
        else:
            reporter.report("export", 99, "Sealing the world")
        if world_dir:
            _finalize_meta(world_dir, "ready")
        reporter.done()
    except Exception as e:
        import traceback
        traceback.print_exc()
        if world_dir:
            _finalize_meta(world_dir, "failed")
        reporter.fail(str(e))
        raise


if __name__ == "__main__":
    main()
