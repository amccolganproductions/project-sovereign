"""Coverage of the garment map; asserts both sides; prints and writes out/gamemap/coverage.md.

    C:\\Users\\afoot\\Documents\\sovereign-envs\\anny\\Scripts\\python.exe spikes/mannequin/gamemap/coverage.py

LEFT side: the map's garment ids == the game catalogue's (catalogue_data.json, generated from
backend/db/outfit_catalogue.py by gen_catalogue_data.py).
RIGHT side: every piece the map names exists in the spike -- garments/__init__.py REGISTRY, the
wardrobe lane (garments/wardrobe_registry.py NAMES) or the head lane (garments/head_registry.py) --
and garment_map.PIECES / SLOT_OF agree with the modules' own LAYER and SLOT constants. The modules
are read with `ast` (no import, so no side effect on the spike's out/ folders).
Every param the map can produce is checked against PIECE_VALID.
"""
from __future__ import annotations

import ast
import itertools
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import adapter  # noqa: E402
import garment_map as GM  # noqa: E402

SPIKE = HERE.parent
GARMENTS = SPIKE / "garments"
OUT = SPIKE / "out" / "gamemap"
SNAP = OUT / "snapshots.json"


# ---------------------------------------------------------------- the spike's registry, via ast
def _consts(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            if n.targets[0].id in ("ID", "SLOT", "LAYER"):
                try:
                    out[n.targets[0].id] = ast.literal_eval(n.value)
                except Exception:
                    pass
    return out


def registry():
    """{id: {SLOT, LAYER, module}} for every REGISTERED module."""
    names = set()
    init = ast.parse((GARMENTS / "__init__.py").read_text(encoding="utf-8"))
    for n in ast.walk(init):
        if isinstance(n, ast.ImportFrom) and n.level == 1 and not n.module:
            names.update(a.name for a in n.names)
    heads = ast.parse((GARMENTS / "head_registry.py").read_text(encoding="utf-8"))
    for n in ast.walk(heads):
        if isinstance(n, ast.ImportFrom) and n.level == 1 and not n.module:
            names.update(a.name for a in n.names)
    ward = ast.parse((GARMENTS / "wardrobe_registry.py").read_text(encoding="utf-8"))
    for n in ward.body:
        if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "NAMES" for t in n.targets):
            names.update(ast.literal_eval(n.value))
    reg = {}
    for nm in sorted(names):
        f = GARMENTS / f"{nm}.py"
        if f.exists():
            c = _consts(f)
            if "ID" in c:
                reg[c["ID"]] = dict(c, module=nm)
    return reg


# ---------------------------------------------------------------- the map's pieces
def entry_branches(e):
    """Every concrete entry under one map entry (sex / child overrides, `by` branches, extras)."""
    out = []

    def walk(x):
        if x is None:
            return
        if x.get("by"):
            for v in x["by"]["values"].values():
                walk(v)
            return
        out.append(x)
        for k in ("F", "M", "child"):
            if isinstance(x.get(k), dict):
                walk(x[k])
        for y in x.get("extra") or []:
            walk(y)

    walk(e)
    return out


def param_combos(spec, garment):
    """All params the entry can resolve to, over the game garment's own param values."""
    p = spec.get("p") or {}
    gps = sorted({v[0] for v in p.values() if isinstance(v, tuple)})
    values = [garment["params"].get(g, [None]) + [None] for g in gps]
    seen = []
    for combo in itertools.product(*values) if gps else [()]:
        inst = dict(zip(gps, combo))
        seen.append(GM.resolve_params(spec, inst))
    return seen


def main():
    data = adapter.data()
    G = data["garments"]
    errors = []

    # ---- LEFT side
    miss = sorted(set(G) - set(GM.MAP))
    extra = sorted(set(GM.MAP) - set(G))
    if miss:
        errors.append(f"catalogue garments with no map entry: {miss}")
    if extra:
        errors.append(f"map entries that are not catalogue garments: {extra}")

    # ---- RIGHT side
    reg = registry()
    used = set()
    for gid, e in GM.MAP.items():
        for b in entry_branches(e):
            if b.get("piece") is not None:
                used.add(b["piece"])
                if b["piece"] not in reg:
                    errors.append(f"{gid}: piece {b['piece']!r} is not in the spike registries")
                if b["piece"] not in GM.PIECES:
                    errors.append(f"{gid}: piece {b['piece']!r} missing from garment_map.PIECES")
                for params in param_combos(b, G.get(gid, {"params": {}})):
                    for k, v in params.items():
                        ok = GM.PIECE_VALID.get(b["piece"], {}).get(k)
                        if ok is None or v not in ok:
                            errors.append(f"{gid}: {b['piece']} param {k}={v!r} not accepted ({ok})")
                if b.get("role") not in (None, "visible", "under", "modesty"):
                    errors.append(f"{gid}: bad role {b.get('role')!r}")
    for pid, f in GM.PIECES.items():
        if pid not in reg:
            errors.append(f"PIECES names {pid!r}: not in the spike registries")
            continue
        if reg[pid].get("LAYER") != f["layer"]:
            errors.append(f"PIECES[{pid}].layer {f['layer']} != module LAYER {reg[pid].get('LAYER')}")
        if GM.SLOT_OF.get(pid) != reg[pid].get("SLOT"):
            errors.append(f"SLOT_OF[{pid}] {GM.SLOT_OF.get(pid)} != module SLOT {reg[pid].get('SLOT')}")
    # ---- dyes: every dye / trim id in the catalogue tables, and every one a snapshot wears, resolves to a hex
    import re
    hexre = re.compile(r"^#[0-9a-fA-F]{6}$")
    for name, d in data["dyes"].items():
        if not hexre.match(str(d.get("hex", ""))):
            errors.append(f"dye {name!r} has no valid hex: {d.get('hex')!r}")
    for name, t in data["trims"].items():
        h = t.get("hex") if isinstance(t, dict) else t
        if h is not None and not hexre.match(str(h)):
            errors.append(f"trim {name!r} has no valid hex: {h!r}")
    if SNAP.exists():
        for s in json.loads(SNAP.read_text(encoding="utf-8")):
            for slot, w in s["outfit"]["worn"].items():
                for k in ("dye", "dye2"):
                    if w.get(k) and w[k] not in data["dyes"]:
                        errors.append(f"{s['name']} {w['g']}: {k} {w[k]!r} is not in the dye table")
                if w.get("trim") and w["trim"] not in data["trims"]:
                    errors.append(f"{s['name']} {w['g']}: trim {w['trim']!r} is not in the trim table")
    if not errors:
        print(f"OK dyes: {len(data['dyes'])} dyes and {len(data['trims'])} trims all resolve to hexes")
    if errors:
        print("COVERAGE ERRORS:")
        for e in errors:
            print("  -", e)
        raise SystemExit(1)
    print(f"OK left side: {len(GM.MAP)} map entries == {len(G)} catalogue garments")
    print(f"OK right side: {len(used)} pieces used, all in the spike registries "
          f"({len(reg)} registered ids; {len(GM.PIECES)} body/accessory pieces known to the adapter)")

    # ---- per slot
    lines = ["# Garment map coverage", "",
             f"Generated by `spikes/mannequin/gamemap/coverage.py`. Catalogue: {len(G)} garments, "
             f"{len(data['slots'])} slots. Map: left side == the catalogue, right side == the spike's registries "
             "(both asserted).", "",
             "## Per slot: how many garments map to which piece, how many are not drawn", "",
             "| slot | garments | drawn | not drawn | pieces (count of garments) |", "|---|---|---|---|---|"]
    by_slot = {}
    for gid, g in G.items():
        by_slot.setdefault(g["slot"], []).append(gid)
    tot_m = tot_n = 0
    for slot in data["slots"]:
        ids = by_slot.get(slot, [])
        if not ids:
            lines.append(f"| {slot} | 0 | 0 | 0 | |")
            continue
        pcs, nd = {}, 0
        for gid in ids:
            bs = [b for b in entry_branches(GM.MAP[gid]) if b.get("piece")]
            if not bs:
                nd += 1
            for b in {b["piece"] for b in bs[:1]}:
                pcs[b] = pcs.get(b, 0) + 1
        tot_m += len(ids) - nd
        tot_n += nd
        lines.append(f"| {slot} | {len(ids)} | {len(ids) - nd} | {nd} | "
                     + ", ".join(f"{k} ({v})" for k, v in sorted(pcs.items(), key=lambda kv: -kv[1])) + " |")
    lines += [f"| **all** | **{len(G)}** | **{tot_m}** | **{tot_n}** | |", ""]

    lines += ["## Every garment", "", "| slot | game garment | shows as | note |", "|---|---|---|---|"]
    for slot in data["slots"]:
        for gid in by_slot.get(slot, []):
            e = GM.MAP[gid]
            bs = entry_branches(e)
            shows = []
            for b in bs:
                if b.get("piece"):
                    ps = ",".join(f"{k}={v}" if not isinstance(v, tuple) else f"{k}<-{v[0]}"
                                  for k, v in sorted(b.get("p", {}).items()))
                    shows.append(b["piece"] + (f"({ps})" if ps else "") + (f" [{b['role']}]" if b.get("role") in ("under", "modesty") else ""))
            note = e.get("note") or (next((b.get("note") for b in bs if b.get("note")), "")) or e.get("reason", "")
            lines.append(f"| {slot} | {gid} | {' / '.join(dict.fromkeys(shows)) or '**not drawn**'} | {note} |")
    lines.append("")

    # ---- the snapshots
    if SNAP.exists():
        snaps = json.loads(SNAP.read_text(encoding="utf-8"))
        lines += ["## The snapshots: worn set -> mapped pieces -> what was dropped", ""]
        for s in snaps:
            r = adapter.adapt(s)
            worn = ", ".join(f"{k}:{v['g']}" for k, v in s["outfit"]["worn"].items())
            lines += [f"### {s['name']} ({s['gender'][0]}, {s['age']}, {s.get('station')}, {s.get('religion_id')}, bmi {s.get('bmi')})",
                      f"_{s.get('why', '')}_", "",
                      f"- worn: {worn}",
                      "- mapped: " + ", ".join(f"`{m['piece']}`" + (f"({','.join(f'{k}={v}' for k, v in m['params'].items())})" if m["params"] else "")
                                               for m in r["mapped_pieces"]),
                      "- added by the adapter: " + (", ".join(f"`{a['piece']}` ({a['why']})" for a in r["added"]) or "nothing"),
                      "- dropped: " + (", ".join(f"{d['game']} ({d['reason']})" for d in r["dropped"]) or "nothing"), ""]
        # edge cases: an undressed soul, shift and nightcap, nothing at all, a bare torso
        lines += ["## Edge cases (modesty and layering; synthetic worn sets on a real soul)", ""]
        base = snaps[0]
        cases = {
            "nothing worn at all (woman)": {},
            "nothing worn at all (man)": {},
            "nightcap + chemise only (woman)": {"head": "nightcap", "shirt": "chemise"},
            "nightcap + shirt only (man)": {"head": "nightcap", "shirt": "shirt"},
            "braies + breast band only (woman)": {"smallclothes": "breast_band"},
            "fur mantle only (man)": {"outer": "fur_mantle"},
            "jupon only (man)": {"over": "jupon"},
            "sideless surcoat only (woman)": {"over": "surcoat_sideless"},
            "cotehardie floor only (woman)": {"body": "cotehardie"},
            "hip cotehardie, no legs (man)": {"body": "doublet"},
        }
        for title, spec in cases.items():
            sex = "Female" if "woman" in title else "Male"
            fake = {"cid": "edge", "name": title, "gender": sex, "age": 30, "physical_traits": [], "roles": [],
                    "is_noble": False, "religion_id": "rel_catholic", "station": "commoner", "physique": {"height_cm": 170, "weight_kg": 65},
                    "outfit": {"worn": {}}}
            for slot, gid in spec.items():
                params = {}
                if gid == "cotehardie":
                    params = {"len": "floor"}
                fake["outfit"]["worn"][slot] = {"g": gid, "slot": slot, "fabric": "wool", "pattern": "plain", "dye": "woad blue", "params": params}
            r = adapter.adapt(fake)
            lines.append(f"- **{title}** -> " + ", ".join(f"`{m['piece']}`" for m in r["mapped_pieces"] if not m["piece"].startswith("hair:"))
                         + "; added: " + (", ".join(f"{a['piece']} ({a['why']})" for a in r["added"]) or "nothing"))
        lines.append("")

    lines += KNOWN_WRONG
    text = "\n".join(lines) + "\n"
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "coverage.md").write_text(text, encoding="utf-8")
    print(text[:6000])
    print(f"... written to {OUT / 'coverage.md'}")


KNOWN_WRONG = [
    "## Stand-ins I expect to read wrong (the map is a placeholder until more pieces are modelled)", "",
    "- Helms are drawn (2026-11-14): `bascinet`, `kettle_hat`, `great_helm` in steel. The bascinet's mail aventail is "
    "painted mail-grey on the steel's material (one fabric per part) and its three visor variants all show as the one "
    "open bascinet; the great helm's cross is a darker steel band. Hair is hidden under helms (and the great helm "
    "hides the beard); the arming cap under a helm is dropped.",
    "- Hats are drawn: `bycocket`, `feather_hat`, `straw_hat`, `kam_hat`, `kettle_hat`, `priests_cap`, `mitre`, "
    "`kippah`, `turban`, `soroka`. Hair shows only below a brimmed hat's edge (`under`: coif cut), is hidden under "
    "a turban or soroka, and braided / plaited / tonsured hair is hidden under every hat but the kippah. A hat wins "
    "over a wimple or coif worn under it (the wimple is dropped). Not drawn: `circlet`, `lunar_circlet`.",
    "- `jubba`, `gardecorps`, `herigaut`, `caftan` all show as the houppelande: a noble's high collar and funnel "
    "sleeves on a commoner's coat. `chain` shows as the lord's chain of office.",
    "- `cassock`, `alb`, `podryasnik`, `thobe`, `deel`, `jewish_tunic`, `kyrtill`, `rubakha` all show as the one loose "
    "belted tunic (`cote`): faith dress is told apart only by colour, length and the pieces around it "
    "(a woman's long kyrtill/rubakha becomes the fitted kirtle).",
    "- `habit` also stands for the nun's habit, the Cathar robe, the Orthodox rason and the lunar gown: a Christian "
    "monastic robe on a Cathar or a priestess.",
    "- `breastplate`, `coat_of_plates`, `brigandine` show as the padded jupon in steel (with a sleeved layer under "
    "it); `vambraces`, `rerebraces`, `full_limb_harness` show as the plate piece, which always brings pauldrons and "
    "a gorget too. Leg harness, poleyns, gauntlets and mail voiders are not drawn.",
    "- Daggers and knives are drawn (`rondel_dagger`, `ballock_dagger`, `baselard`, `seax`, `eating_knife`); keys, "
    "paternoster, pomander, pilgrim badge, medallion, Thor's hammer and the lunnitsa are drawn. Stand-ins: `pendant` "
    "-> the medallion, `hammer_pendant` -> Thor's hammer, `lunar_talisman` -> the lunnitsa crescent. Still not shown, "
    "so identity by trinket is lost: `livery_badge`, `shears`, `tengri_talisman`, all rings, brooches, bracelets, "
    "dress pins, circlets.",
    "- Aprons (`work_apron`, `linen_apron`), `poneva`, `lunar_mantlet` and `baldric` are drawn. An apron worn over a "
    "layer-2 body garment (a cotehardie or doublet) takes its layer and hides it: a sleeved under-layer in that cloth "
    "is supplied; the baldric is the girdle row (no second belt); a mantlet under a cloak loses to the cloak.",
    "- Params the pieces cannot take are dropped silently: neckline, fitting (close / loose), short sleeves, "
    "tippets, a calf length (rounded to knee or ankle/floor), toe shapes.",
    "- The bake wears every hood thrown back (head_plan.HOODS_UP_AS_DOWN): `liripipe_hood` and `monk_cowl` worn up "
    "show as a cape at the shoulders.", "",
]

if __name__ == "__main__":
    main()
