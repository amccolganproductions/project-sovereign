"""
Headless probe: THE SKIN LINE — colouring runs in families (2026-09-28).

User report: in a fresh world the player came out ginger and fair while his
mother's portrait looked South Asian. roll_physique rolls every complexion on
its own; physique.harmonise_* now settles a family SKIN LINE after the roll.
The user's rules: "if a family member gets a tanned kind of skin colour, all
the siblings/children do", and "I just don't want to see a ginger kid from a
dark skinned parent" (a tanned-line soul carries dark hair only).

Asserts:
  a. roll_physique is untouched: a fixed sample of sheets hashes to the golden
     digest taken before the skin line existed, and applying a line changes
     no key but complexion / hair_colour / hair_base / skin_line / skin_rolled.
  b. After the harmoniser, every parent/child pair and every set of full
     siblings obeys the rule — in memory at the forge (a Realm built by
     generate_family, over the links insert_into_db will write) and over a
     whole world graph (harmonise_skin_lines_db on a COPY of the world).
  c. A tanned parent's children are all tanned-line.
  d. Albino stays pale with white hair, whatever the line, and still passes
     a tanned line down.
  e. The newborn path (lifecycle._give_birth) and the placeholder-household
     mint apply the rule.
  +  Every tanned-line soul's hair is dark (never red, auburn, fair, flaxen);
     a grey head's underlying base is dark too; a light line keeps its hair.

Runs on a COPY of the world (the runner's SOVEREIGN_PROBE_SRC_DB):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe skin_line_probe
"""
import copy
import datetime
import hashlib
import json
import os
import random
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import physique as ph  # noqa: E402

BACKEND = os.path.join(os.path.dirname(__file__), "..")
SRC_DB = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or os.path.join(
    BACKEND, "worlds", "legacy", "world.kuzu")
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or os.path.dirname(__file__), "skin_line_probe_tmp")

# sha1 of the sample below, taken from roll_physique BEFORE the skin line
# existed (HEAD e9378da). A change here means the physique:{cid} stream moved.
GOLDEN = "a01a85ea45a8dd98c1198cb029863354f2a9b7a9"
_SAMPLE_TRAITS = [[], ["Beautiful"], ["Hideous"], ["Strong"], ["Albino"],
                  ["Frail", "Comely"], ["Giant"], ["Gluttonous"]]
LIGHT_HAIR = {"red", "auburn", "fair", "flaxen"}
LINE_KEYS = {"complexion", "hair_colour", "hair_base", ph.SKIN_LINE_KEY,
             ph.SKIN_ROLLED_KEY}

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if detail and not cond else ""))


def fresh_world(tag):
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    return dst


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def sample_sheets():
    return [ph.roll_physique(f"skinprobe:{i}", "Female" if i % 2 else "Male",
                             (i * 7) % 80, _SAMPLE_TRAITS[i % len(_SAMPLE_TRAITS)],
                             religion_id=("rel_catholic" if i % 3 == 0 else None))
            for i in range(240)]


def sheet_ok(p, line, albino=False):
    """(ok, why) — one settled sheet against the rule for its line."""
    if p.get(ph.SKIN_LINE_KEY) != line:
        return False, f"skin_line {p.get(ph.SKIN_LINE_KEY)} != {line}"
    comp, hair = p.get("complexion"), p.get("hair_colour")
    if albino or p.get("eye_colour") == "pale pink-grey":
        # The line never recolours an albino (the trait owns the colouring;
        # portrait.MARK_OVERRIDES paints it even over a sheet rolled before
        # the trait landed). An albino-rolled sheet is pale and white.
        touched = {"complexion", "hair_colour"} & set(p.get(ph.SKIN_ROLLED_KEY) or {})
        if touched:
            return False, f"albino recoloured {touched}"
        if p.get("eye_colour") == "pale pink-grey":
            return (comp == "pale" and hair == "white"), f"albino {comp}/{hair}"
        return True, ""
    if line == ph.SKIN_TANNED:
        if comp not in ("tanned",) + ph.SKIN_MARKS:
            return False, f"tanned line, complexion {comp}"
        if hair in LIGHT_HAIR or not (hair in ph.DARK_HAIR or hair in ("grey", "white", "balding")):
            return False, f"tanned line, hair {hair}"
        if hair == "grey" and p.get("hair_base") not in ph.DARK_HAIR:
            return False, f"tanned line, grey base {p.get('hair_base')}"
    else:
        if comp == "tanned":
            return False, "light line, complexion tanned"
    return True, ""


def family_violations(sheets, parents, albino_ids=()):
    """Every broken rule over {cid: sheet} + {child: [parents]} (a list)."""
    bad = []
    albino_ids = set(albino_ids)
    for cid, p in sheets.items():
        if p is None:
            continue
        line = ph.skin_line_of(p)
        ok, why = sheet_ok(p, line, cid in albino_ids)
        if not ok:
            bad.append((cid, why))
        plines = [ph.skin_line_of(sheets[q]) for q in parents.get(cid) or ()
                  if sheets.get(q) is not None]
        if plines:
            want = ph.SKIN_TANNED if ph.SKIN_TANNED in plines else ph.SKIN_LIGHT
            if line != want:
                bad.append((cid, f"line {line} but parents {plines}"))
    groups = {}
    for cid, ps in parents.items():
        if sheets.get(cid) is not None and ps:
            groups.setdefault(frozenset(ps), []).append(cid)
    for ps, kids in groups.items():
        lines = {ph.skin_line_of(sheets[k]) for k in kids}
        if len(lines) > 1:
            bad.append((sorted(kids)[0], f"full siblings disagree {lines}"))
    return bad, groups


# ---------------------------------------------------------------------------
# a / d / hair — the pure functions
# ---------------------------------------------------------------------------

def check_pure():
    sheets = sample_sheets()
    # THE SEAT (appearance epic) is a NEW key drawn from its own stream
    # (`physique-seat:{cid}`), appended after the main roll: it is left out of
    # the digest, which still hashes every key roll_physique returned before
    # it — so the GOLDEN below is the same constant and still proves the
    # physique:{cid} stream did not move.
    digest = hashlib.sha1(json.dumps(
        [{k: v for k, v in s.items() if k not in ("buttocks", "hair_way")} for s in sheets],
        sort_keys=True).encode()).hexdigest()
    check("a: roll_physique sample is byte-identical to the pre-skin-line golden",
          digest == GOLDEN, digest)
    check("a: every sample sheet carries the seat", all("buttocks" in s for s in sheets))

    stray, light_hair_moved, rule_bad, idem_bad, order_bad = [], 0, [], 0, 0
    for i, s in enumerate(sheets):
        cid = f"skinprobe:{i}"
        for line in ph.SKIN_LINES:
            p = copy.deepcopy(s)
            ph.apply_skin_line(p, cid, line)
            for k in set(s) | set(p):
                if k not in LINE_KEYS and s.get(k) != p.get(k):
                    stray.append((i, k))
            ok, why = sheet_ok(p, line)
            if not ok:
                rule_bad.append((i, line, why))
            if line == ph.SKIN_LIGHT and p.get("hair_colour") != s.get("hair_colour"):
                light_hair_moved += 1
            if ph.apply_skin_line(copy.deepcopy(p), cid, line):
                idem_bad += 1
            # founder-settled at mint, then re-settled from parents: the same
            # sheet as settling once (the skin_rolled memory).
            q = copy.deepcopy(s)
            ph.settle_founder_skin(q, cid)
            ph.apply_skin_line(q, cid, line)
            strip = lambda d: {k: v for k, v in d.items() if k != ph.SKIN_ROLLED_KEY}
            if strip(q) != strip(p):
                order_bad += 1
    check("a: a skin line touches no field but tone, hair, hair base and its own keys",
          not stray, str(stray[:5]))
    check("rule holds on every sample sheet under both lines", not rule_bad, str(rule_bad[:5]))
    check("a light line keeps the rolled hair", light_hair_moved == 0, str(light_hair_moved))
    check("applying a line twice changes nothing the second time", idem_bad == 0, str(idem_bad))
    check("founder-settle then parent-settle == parent-settle alone", order_bad == 0, str(order_bad))

    # A tanned founder who rolled red hair comes out dark-haired.
    red = next((i for i, s in enumerate(sheets)
                if s["hair_colour"] in LIGHT_HAIR and s["eye_colour"] != "pale pink-grey"), None)
    if red is not None:
        p = copy.deepcopy(sheets[red])
        p["complexion"] = "tanned"                   # as if it rolled tanned
        ph.settle_founder_skin(p, f"skinprobe:{red}")
        check("a tanned founder with light hair is given dark hair",
              p["hair_colour"] in ph.DARK_HAIR and p[ph.SKIN_LINE_KEY] == ph.SKIN_TANNED,
              str(p["hair_colour"]))

    # Age marks are marks, not tones.
    for mark in ph.SKIN_MARKS:
        p = copy.deepcopy(sheets[0])
        p["complexion"] = mark
        ph.apply_skin_line(p, "skinprobe:mark", ph.SKIN_TANNED)
        check(f"a '{mark}' complexion survives a tanned line", p["complexion"] == mark)

    # A grey head of a tanned line says a DARK base, with and without a cid.
    found_grey = 0
    for i in range(4000):
        cid = f"skinprobe:grey:{i}"
        s = ph.roll_physique(cid, "Male", 52, [])
        if s["hair_colour"] != "grey" or ph._derive_base_hair(None, cid) in ph.DARK_HAIR:
            continue
        found_grey += 1
        ph.apply_skin_line(s, cid, ph.SKIN_TANNED)
        with_cid = ph.describe_physique(s, "Male", 52, cid=cid)
        without = ph.describe_physique(s, "Male", 52)
        base = s.get("hair_base")
        check("a tanned grey head's base colour is dark", base in ph.DARK_HAIR, str(base))
        check("describe_physique says the dark base with a cid",
              f"greying {base}" in with_cid, with_cid)
        check("describe_physique says the same base without a cid",
              f"greying {base}" in without, without)
        ph.apply_skin_line(s, cid, ph.SKIN_LIGHT)
        check("on a light line the grey head's base returns to its derived colour",
              s.get("hair_base") == ph._derive_base_hair(None, cid), str(s.get("hair_base")))
        break
    check("found a grey head with a light derived base to test", found_grey > 0)

    # d: albino.
    alb = ph.roll_physique("skinprobe:albino", "Female", 30, ["Albino"])
    child = ph.roll_physique("skinprobe:albino-kid", "Male", 8, [])
    tan_parent = ph.roll_physique("skinprobe:albino-par", "Male", 55, [])
    tan_parent[ph.SKIN_LINE_KEY] = ph.SKIN_TANNED
    fam = {"skinprobe:albino-par": tan_parent, "skinprobe:albino": alb,
           "skinprobe:albino-kid": child}
    par = {"skinprobe:albino": ["skinprobe:albino-par"],
           "skinprobe:albino-kid": ["skinprobe:albino"]}
    ph.harmonise_sheets(fam, par, albino_ids={"skinprobe:albino"})
    check("d: an albino of a tanned line stays pale",
          alb["complexion"] == "pale", alb["complexion"])
    check("d: an albino of a tanned line keeps white hair",
          alb["hair_colour"] == "white", alb["hair_colour"])
    check("d: an albino still carries (and passes) the tanned line",
          alb[ph.SKIN_LINE_KEY] == ph.SKIN_TANNED
          and child[ph.SKIN_LINE_KEY] == ph.SKIN_TANNED)
    ok, why = sheet_ok(child, ph.SKIN_TANNED)
    check("d: the albino's own child is settled tanned", ok, why)

    # b/c on a synthetic three-generation tree: one tanned grandparent.
    tree = {f"t{i}": ph.roll_physique(f"skinprobe:tree:{i}", "Male" if i % 2 else "Female",
                                      70 - 20 * (i // 4), [])
            for i in range(12)}
    for p in tree.values():
        p["complexion"] = "fair"                     # every founder light...
        p.pop(ph.SKIN_LINE_KEY, None)
    tree["t0"]["complexion"] = "weathered"
    tree["t0"][ph.SKIN_LINE_KEY] = ph.SKIN_TANNED    # ...but a weathered tanned grandmother
    tparents = {"t2": ["t0", "t1"], "t3": ["t0", "t1"], "t5": ["t2", "t4"],
                "t6": ["t2", "t4"], "t8": ["t4"], "t9": ["t7", "t8"], "t10": ["t5", "t11"]}
    ph.harmonise_sheets(tree, tparents, order=sorted(tree, key=lambda c: int(c[1:])))
    bad, _g = family_violations(tree, tparents)
    check("b: a synthetic three-generation tree obeys the rule", not bad, str(bad[:5]))
    check("c: a weathered tanned grandmother's line reaches her great-grandchild",
          ph.skin_line_of(tree["t10"]) == ph.SKIN_TANNED)
    check("the weathered grandmother keeps her weathered skin",
          tree["t0"]["complexion"] == "weathered")
    check("a line that never met a tanned parent stays light",
          ph.skin_line_of(tree["t9"]) == ph.SKIN_LIGHT)


# ---------------------------------------------------------------------------
# b / c — the forge, in memory
# ---------------------------------------------------------------------------

def check_forge_memory():
    from db import population_engine as pe
    from db.generator import generate_character
    families = tanned_families = pairs = 0
    all_bad = []
    for seed in range(14):
        random.seed(9100 + seed)
        realm = pe.Realm()
        realm.default_religion_id = "rel_catholic"
        lord = generate_character("Probe Lord", 34, "Male", "Count", is_noble=True,
                                  current_date=pe.START_DATE)
        lord.religion_id = "rel_catholic"
        realm.add(lord, role="Player")
        pe.generate_family(realm, lord, preset="large_family")
        pe.harmonise_gen_skin(realm)
        sheets = {e["char"].id: ph.get_physique(e["char"].physique) for e in realm.characters}
        links = pe._gen_parent_links(realm)
        albino = {e["char"].id for e in realm.characters
                  if "Albino" in list(e["char"].physical_traits or [])
                  + list(e["char"].visible_traits or [])}
        bad, groups = family_violations(sheets, links, albino)
        all_bad.extend(bad)
        families += 1
        pairs += sum(len(v) for v in links.values())
        if any(ph.skin_line_of(p) == ph.SKIN_TANNED for p in sheets.values() if p):
            tanned_families += 1
        # c: a tanned parent's children are all tanned-line.
        for kid, ps in links.items():
            if any(ph.skin_line_of(sheets[q]) == ph.SKIN_TANNED for q in ps if sheets.get(q)):
                if ph.skin_line_of(sheets[kid]) != ph.SKIN_TANNED:
                    all_bad.append((kid, "c: tanned parent, light child"))
        # The lord and his full siblings share one line.
        lord_ps = frozenset(links.get(lord.id) or [])
        if lord_ps:
            sibs = groups.get(lord_ps, [])
            if len({ph.skin_line_of(sheets[s]) for s in sibs}) > 1:
                all_bad.append((lord.id, "the lord and his siblings disagree"))
    check(f"b: {families} forged families obey the rule in memory ({pairs} parent links)",
          not all_bad, str(all_bad[:5]))
    check("the forged sample holds tanned families to test", tanned_families > 0,
          str(tanned_families))
    check("the forged sample holds light families too", tanned_families < families,
          str(tanned_families))


# ---------------------------------------------------------------------------
# b / c / e — the graph (a COPY of the world)
# ---------------------------------------------------------------------------

def graph_state(conn):
    sheets, albino = {}, set()
    for cid, raw, traits in rows(conn, "MATCH (c:Character) RETURN c.id, "
                                       "coalesce(c.physique, ''), c.physical_traits"):
        sheets[cid] = ph.get_physique(raw)
        if "Albino" in (traits or []):
            albino.add(cid)
    parents = {}
    for pid, cid in rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                               "RETURN p.id, c.id"):
        lst = parents.setdefault(cid, [])
        if pid not in lst:
            lst.append(pid)
    return sheets, parents, albino


def check_graph():
    print(f"source world: {SRC_DB}")
    if not os.path.exists(SRC_DB):
        print("SKIP: no source world to copy")
        return
    db = kuzu.Database(fresh_world("skin"))
    conn = kuzu.Connection(db)
    try:
        n = ph.harmonise_skin_lines_db(conn)
        sheets, parents, albino = graph_state(conn)
        print(f"   whole-world pass rewrote {n} sheets over {len(sheets)} souls, "
              f"{sum(len(v) for v in parents.values())} parent links")
        linked = [c for c in parents if sheets.get(c)]
        check("the world copy has parent links to test", len(linked) > 0, str(len(linked)))
        bad, groups = family_violations(sheets, parents, albino)
        check("b: every parent/child pair and full-sibling set in the world obeys the rule",
              not bad, str(bad[:5]))
        check("the world holds sibling sets to test",
              any(len(v) > 1 for v in groups.values()))
        tanned_kids = [c for c, ps in parents.items() if sheets.get(c) and any(
            ph.skin_line_of(sheets[q]) == ph.SKIN_TANNED for q in ps if sheets.get(q))]
        check("c: every child of a tanned parent is tanned-line",
              all(ph.skin_line_of(sheets[c]) == ph.SKIN_TANNED for c in tanned_kids)
              and len(tanned_kids) > 0, str(len(tanned_kids)))
        tanned = [c for c, p in sheets.items() if p and ph.skin_line_of(p) == ph.SKIN_TANNED
                  and c not in albino and p.get("eye_colour") != "pale pink-grey"]
        check("every tanned-line soul in the world has dark (or aged) hair",
              all(sheets[c].get("hair_colour") not in LIGHT_HAIR for c in tanned)
              and len(tanned) > 0, str(len(tanned)))
        check("the whole-world pass is idempotent (a second run rewrites nothing)",
              ph.harmonise_skin_lines_db(conn) == 0)

        today = rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        today = today[0][0] if today and today[0][0] else datetime.date(1066, 1, 1)
        check_newborns(conn, today)
        check_placeholder_household(conn, today)
    finally:
        try:
            conn.close()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass


def _fixture(conn, cid, name, age, gender, line, hair="red", comp="fair"):
    from db.placeholder_generator import insert_placeholder_char
    dob = datetime.date(1066 - age, 3, 3)
    insert_placeholder_char(conn, cid, name, dob, gender, roles=["Resident"])
    p = ph.get_physique(rows(conn, "MATCH (c:Character {id: $id}) RETURN c.physique",
                             {"id": cid})[0][0])
    p.pop(ph.SKIN_ROLLED_KEY, None)
    p["complexion"], p["hair_colour"], p[ph.SKIN_LINE_KEY] = comp, hair, line
    if line == ph.SKIN_TANNED:
        p["complexion"], p["hair_colour"] = "weathered", "black"
    conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                 {"id": cid, "p": json.dumps(p)})
    return cid


def _kids_of(conn, cid):
    return [r[0] for r in rows(conn, "MATCH (m:Character {id: $m})-[:IS_PARENT_OF]->"
                                     "(k:Character) RETURN DISTINCT k.id ORDER BY k.id",
                               {"m": cid})]


def check_newborns(conn, today):
    from db import lifecycle_engine as lc
    day = today.toordinal() + 3
    cases = (("tan_dad", ph.SKIN_TANNED, ph.SKIN_LIGHT, ph.SKIN_TANNED),
             ("tan_mum", ph.SKIN_LIGHT, ph.SKIN_TANNED, ph.SKIN_TANNED),
             ("light", ph.SKIN_LIGHT, ph.SKIN_LIGHT, ph.SKIN_LIGHT))
    for tag, dad_line, mum_line, want in cases:
        dad = _fixture(conn, f"skinprobe_{tag}_dad", f"Osric Skinprobe {tag}", 30, "Male", dad_line)
        mum = _fixture(conn, f"skinprobe_{tag}_mum", f"Edith Skinprobe {tag}", 25, "Female", mum_line)
        # Many births, so a rolled 'tanned' and a rolled light hair both land.
        kids = []
        for k in range(10):
            row = {"cid": mum, "name": f"Edith Skinprobe {tag}",
                   "dob": datetime.date(1041, 3, 3), "gender": "Female",
                   "health": 80, "noble": False, "placeholder": True,
                   "roles": ["Resident"], "sick_until": 0, "sick_fate": "",
                   "due": datetime.date.fromordinal(day + 400 * k), "by": dad}
            lc._give_birth(conn, row, day + 400 * k, None, {})
        kids = _kids_of(conn, mum)
        check(f"e: the {tag} couple's newborns are delivered", len(kids) >= 10, str(len(kids)))
        wrong = []
        for kid in kids:
            p = ph.get_physique(rows(conn, "MATCH (c:Character {id: $id}) RETURN c.physique",
                                     {"id": kid})[0][0])
            ok, why = sheet_ok(p, want)
            if not ok:
                wrong.append((kid, why))
        check(f"e: every newborn of the {tag} couple is settled {want}-line",
              not wrong, str(wrong[:3]))


def check_placeholder_household(conn, today):
    from db.placeholder_generator import generate_placeholder_household
    loc = rows(conn, "MATCH (l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1")
    if not loc:
        check("a location to house the probe household", False)
        return
    minted = []
    random.seed(4242)
    for _ in range(8):
        minted += [m["id"] for m in generate_placeholder_household(conn, loc[0][0], today)]
    sheets, parents, albino = graph_state(conn)
    fam = set(minted) | {q for c in minted for q in parents.get(c, [])}
    sub_sheets = {c: sheets.get(c) for c in fam}
    sub_parents = {c: ps for c, ps in parents.items() if c in fam}
    bad, _g = family_violations(sub_sheets, sub_parents, albino)
    check(f"e: {len(minted)} souls of 8 minted households obey the rule",
          not bad and len(minted) > 0, str(bad[:5]))


def main():
    try:
        check_pure()
        check_forge_memory()
        check_graph()
    finally:
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
