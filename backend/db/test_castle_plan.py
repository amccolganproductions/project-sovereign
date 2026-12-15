"""
Seed-sweep validation of the castle plan solver: 5 tiers x 50 fort seeds,
each with a realistic fake manifest built from the household composition
tables (no DB needed). Run:

    .venv\\Scripts\\python.exe db\\test_castle_plan.py
"""
import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import sys

from db.castle_tier import BED_ASSET_CAPACITY
from db.castle_plan import solve_plan, validate_plan
from db.household_generator import GUEST_CHAMBERS, ROLE_CATALOG


def fake_manifest(tier, seed):
    """Mirror household_manifest's output shape for a full tier roster."""
    import random
    rng = random.Random(seed)
    cid_n = [0]

    def cid():
        cid_n[0] += 1
        return f"c{seed}_{cid_n[0]:03d}"

    # THE LORD SLEEPS ALONE (2026-10-06): his bedchamber owns the lord only,
    # and the consort, any other wife and each concubine own a chamber of their
    # own on the family floor (a wife's step-child on a trundle by her bed).
    reqs = [{
        "kind": "canopy_chamber", "label": "Lord's Bedchamber",
        "owners": [cid()], "beds": [["Lord's Bed", 1]],
        "near": "solar", "z": "top",
    }]
    n_women = 1 + (1 if rng.random() < 0.35 else 0) + rng.randint(0, 2)
    for _ in range(n_women):
        woman = [cid()]
        if rng.random() < 0.3:
            woman.append(cid())
        beds = [["Bed", 1]] + ([["Trundle Bed", len(woman) - 1]]
                               if len(woman) > 1 else [])
        reqs.append({"kind": "canopy_chamber", "label": None, "owners": woman,
                     "beds": beds, "near": "canopy_chamber", "z": "top"})
    n_kids = rng.randint(0, 4)
    if n_kids:
        kids = [cid() for _ in range(n_kids)]
        reqs.append({"kind": "canopy_chamber", "label": "Children's Chamber",
                     "owners": kids, "beds": [["Bed", n_kids]],
                     "near": "canopy_chamber", "z": "top"})
    for _ in range(rng.randint(0, 2)):   # noble kin pairs
        pair = [cid() for _ in range(rng.randint(1, 2))]
        reqs.append({"kind": "canopy_chamber", "label": None, "owners": pair,
                     "beds": [["Bed", len(pair)]], "near": "canopy_chamber",
                     "z": "top"})

    pallets = []
    dorm = {"Female": [], "Male": []}
    garrison = []
    for key, spec in ROLE_CATALOG.items():
        n = spec["counts"][tier - 1]
        members = [cid() for _ in range(n)]
        if not members:
            continue
        if spec["sleep"] == "officer_chamber":
            for m in members:
                deps = [cid()] if (tier >= 3 and rng.random() < 0.45) else []
                beds = [["Bed", 1]] + ([["Trundle Bed", len(deps)]] if deps else [])
                reqs.append({"kind": "officer_chamber",
                             "label": f"The {spec['title']}'s Chamber",
                             "owners": [m] + deps, "beds": beds,
                             "near": "family", "z": None})
        elif spec["sleep"] == "lodging_chamber":
            for m in members:
                reqs.append({"kind": "lodging_chamber", "label": None,
                             "owners": [m], "beds": [["Bed", 1]],
                             "near": "lodging_range", "z": None})
        elif spec["sleep"] == "pallet":
            pallets.append({"room_role": spec["workroom"] or "great_hall",
                            "count": n, "asset": "Straw Pallet", "owners": members})
        elif spec["sleep"] == "servant_dorm":
            for m in members:
                dorm["Female" if rng.random() < spec["gender"] else "Male"].append(m)
        elif spec["sleep"] == "barracks_bunks":
            garrison.extend(members)
    for gender, cids in dorm.items():
        if cids:
            reqs.append({"kind": "servant_dorm",
                         "label": "Maids' Dormitory" if gender == "Female"
                         else "Servants' Dormitory",
                         "owners": cids, "beds": [["Cot", len(cids)]],
                         "near": "kitchen", "z": None})
    if garrison:
        reqs.append({"kind": "barracks_bunks", "label": None, "owners": garrison,
                     "beds": [["Bunk Bed", (len(garrison) + 1) // 2]],
                     "near": "gatehouse", "z": None})
    for _ in range(GUEST_CHAMBERS[tier - 1]):
        reqs.append({"kind": "guest_chamber", "label": None, "owners": [],
                     "beds": [["Bed", 1]], "near": "lodging_range", "z": None})

    return {"fort_id": f"test_fort_{tier}_{seed}", "tier": tier, "lord": "c_lord",
            "requirements": reqs, "pallets": pallets,
            "workrooms": ["great_hall", "kitchen", "chapel"]}


from db.castle_placement_audit import roster_size  # noqa: E402  (the generator's bed check counts the same souls)


def plan_capacity(plan):
    return sum(
        BED_ASSET_CAPACITY.get(a, 1) * n
        for r in plan["rooms"] for a, n in r["beds"])


def sleeping_spots_assigned(plan):
    return sum(len(r["owner_cids"]) for r in plan["rooms"])


def solve_pre_post(fort_id, manifest):
    """The plan as solve_plan returns it, and as it stood BEFORE THE SLEEPERS
    FIT (castle_plan.fit_sleepers): the same solve with the fit stubbed out,
    then the real fit on a copy — which is exactly what solve_plan does."""
    import copy
    from db import castle_plan as cp
    real = cp.fit_sleepers
    cp.fit_sleepers = lambda plan, log=None: []
    try:
        pre = cp.solve_plan(fort_id, manifest, {})
    finally:
        cp.fit_sleepers = real
    post = copy.deepcopy(pre)
    real(post)
    return pre, post


def with_cradles(pre, seed):
    """A copy of an UNFITTED plan whose mothers have babes in arms (the fake
    rosters have none): household_manifest lays each babe in a cradle in her
    mother's chamber — a wife's, or the solar when the lord is a ruling lady.
    No rng: the first family chamber after the solar takes one, the second two
    on every third seed, and the solar one on every fourth."""
    import copy
    cv = copy.deepcopy(pre)
    fam = [r for r in cv["rooms"] if r["kind"] == "family_chamber"
           and r["key"] != "solar" and r.get("owner_cids")]
    if fam:
        fam[0]["cradles"] = int(fam[0].get("cradles", 0) or 0) + 1
    if len(fam) > 1 and seed % 3 == 0:
        fam[1]["cradles"] = int(fam[1].get("cradles", 0) or 0) + 2
    if seed % 4 == 0:
        for r in cv["rooms"]:
            if r["key"] == "solar":
                r["cradles"] = int(r.get("cradles", 0) or 0) + 1
    return cv


def crowded(pre):
    """A copy of an UNFITTED plan whose private chambers are crowded past
    their floors (the fake rosters seldom are): every wife's or kinsman's
    chamber takes one to three dependants on trundles, the fullest family
    chamber (the children's) three more children and two nursemaids, and
    every other officer a dependant. No rng. THE SLEEPERS FIT must bed the
    overflow without putting anyone in another named person's room (the
    lord's bed least of all) or moving any chamber's master out."""
    import copy
    cv = copy.deepcopy(pre)
    fam = [r for r in cv["rooms"] if r["kind"] == "family_chamber"
           and r["key"] != "solar" and r.get("owner_cids")]
    for i, r in enumerate(fam):
        k = i % 3 + 1
        r["owner_cids"] = list(r["owner_cids"]) + [f"{r['key']}_dep{j}" for j in range(k)]
        r["beds"] = [list(b) for b in r["beds"]] + [["Trundle Bed", k]]
    if fam:
        kids = max(fam, key=lambda r: sum(n for a, n in r["beds"] if a == "Bed"))
        kids["owner_cids"] = (list(kids["owner_cids"]) + [f"{kids['key']}_kid{j}" for j in range(3)]
                              + [f"{kids['key']}_nurse{j}" for j in range(2)])
        kids["beds"] = [list(b) for b in kids["beds"]] + [["Bed", 3], ["Trundle Bed", 2]]
    offs = [r for r in cv["rooms"] if r["kind"] == "officer_chamber" and r.get("owner_cids")]
    for i, r in enumerate(offs):
        if i % 2 == 0:
            r["owner_cids"] = list(r["owner_cids"]) + [f"{r['key']}_dep"]
            r["beds"] = [list(b) for b in r["beds"]] + [["Trundle Bed", 1]]
    return cv


def main():
    import contextlib
    import io
    import hashlib
    from collections import Counter
    from db.castle_grammar import assemble
    from db.castle_grammar.strips import role_min, round_council
    from db import castle_placement_audit as placement

    failures = []
    stats = []
    # THE FOOTPRINT LAW, measured over the sweep (castle_placement_audit):
    # every plan is furnished as emit_interior furnishes it and each piece is
    # taken as its whole footprint. The first four must be ZERO.
    place_tot = Counter()
    under_min = Counter()        # (kind, archetype) -> rooms under role_min
    council_seats = []
    capacity_short = 0
    # The rooms' reasons and THE SLEEPERS FIT's owner law (review 2026-10-18):
    # every horse in a stall, every solar its Map Table, every cradle stood;
    # no private chamber given a stranger, none emptied of its master. The
    # cradle pass furnishes each plan again with babes in arms (with_cradles).
    reason_tot = Counter()
    law_tot = Counter()
    law_ex = {"gained": [], "lost_owner": []}
    cradle_tot = Counter()
    crowd_tot = Counter()
    for tier in (1, 2, 3, 4, 5):
        is_grammar = assemble.handles(tier)
        signatures = set()
        archetypes = Counter()
        attempts = Counter()
        for seed in range(50):
            manifest = fake_manifest(tier, seed)
            try:
                pre, plan = solve_pre_post(manifest["fort_id"], manifest)
            except Exception as exc:
                failures.append((tier, seed, [f"fallback: {exc}"]))
                continue
            from db.castle_plan import fit_sleepers

            if is_grammar:
                audit_issues = assemble.audit(plan)
                if audit_issues:
                    failures.append((tier, seed, ["audit"] + audit_issues[:3]))
                sig_str = f"{plan.get('archetype')}:{plan.get('storeys')}:{round(plan['width'])}x{round(plan['length'])}:{sorted((r['kind'], r['z'], round(r['rect'][0], 1), round(r['rect'][1], 1)) for r in plan['rooms'])}:{sorted((d['a'], d['b']) for d in plan['doors'])}"
                signatures.add(hashlib.sha1(sig_str.encode("utf-8")).hexdigest())
                archetypes[plan.get("archetype")] += 1
                attempts[plan.get("attempt", 0)] += 1

            issues = validate_plan(plan)
            need = roster_size(manifest)
            cap = plan_capacity(plan)
            assigned = sleeping_spots_assigned(plan)
            if issues:
                failures.append((tier, seed, issues[:3]))
            if cap < need:
                failures.append((tier, seed, [f"capacity {cap} < roster {need}"]))
            # every owner in the manifest must appear in some room
            manifest_owners = set()
            for r in manifest["requirements"]:
                manifest_owners.update(r["owners"])
            for p in manifest["pallets"]:
                manifest_owners.update(p["owners"])
            plan_owners = set()
            for r in plan["rooms"]:
                plan_owners.update(r["owner_cids"])
            missing = manifest_owners - plan_owners
            if missing:
                failures.append((tier, seed, [f"{len(missing)} owners unhoused"]))
            stats.append((tier, plan["width"], plan["length"],
                          len(plan["rooms"]),
                          max(r["z"] for r in plan["rooms"]), cap, need))

            pieces, shed, _lines = placement.furnish(plan)
            pc, pex, _pk = placement.measure(plan, pieces, shed)
            for what in ("door", "outside", "overlap", "far"):
                place_tot[what] += pc[what]
                if pc[what]:
                    failures.append((tier, seed, [f"placement {what}: {pc[what]} {pex[what][:3]}"]))
            for what in ("pieces", "beds_requested", "beds_placed"):
                place_tot[what] += pc[what]
            if pc["bed_capacity_placed"] < need:
                capacity_short += 1
                failures.append((tier, seed, [f"placed bed capacity {pc['bed_capacity_placed']} < roster {need}"]))
            for what in ("horses", "horse_out", "stalls", "stall_empty", "solars",
                         "solar_no_map", "cradles_requested", "cradles_placed"):
                reason_tot[what] += pc[what]
            if pc["horse_out"]:
                failures.append((tier, seed, [f"horses outside a stall: {pc['horse_out']} {pex.get('horse_out')}"]))
            if pc["solar_no_map"]:
                failures.append((tier, seed, [f"solar without its Map Table {pex.get('solar_no_map')}"]))
            lc, lex = placement.owner_law(pre, plan)
            for what in ("private", "gained", "lost_owner"):
                law_tot[what] += lc[what]
            for what in ("gained", "lost_owner"):
                if lc[what]:
                    failures.append((tier, seed, [f"sleepers fit {what}: {lc[what]} {lex[what]}"]))
                    law_ex[what].extend(lex[what][:1])
            # the cradle pass: the same plan with babes in arms, fitted and furnished
            cv0 = with_cradles(pre, seed)
            cv = __import__("copy").deepcopy(cv0)
            with contextlib.redirect_stdout(io.StringIO()):
                fit_sleepers(cv)
            cpieces, cshed, _cl = placement.furnish(cv)
            cc, cex = placement.measure(cv, cpieces, cshed)[:2]
            for what in ("cradles_requested", "cradles_placed", "door", "outside", "overlap",
                         "far", "solar_no_map", "horse_out"):
                cradle_tot[what] += cc[what]
            for what in ("door", "outside", "overlap", "far"):
                if cc[what]:
                    failures.append((tier, seed, [f"cradle pass placement {what}: {cc[what]} {cex[what][:3]}"]))
            if cc["cradles_placed"] < cc["cradles_requested"]:
                failures.append((tier, seed, [f"cradles lost: {cc['cradles_requested'] - cc['cradles_placed']} {cex.get('cradle_lost')}"]))
            if cc["solar_no_map"]:
                failures.append((tier, seed, [f"cradle pass: solar without its Map Table"]))
            clc, clex = placement.owner_law(cv0, cv)
            for what in ("gained", "lost_owner"):
                cradle_tot["law_" + what] += clc[what]
                if clc[what]:
                    failures.append((tier, seed, [f"cradle pass sleepers fit {what}: {clc[what]} {clex[what]}"]))
            if validate_plan(cv):
                failures.append((tier, seed, ["cradle pass: " + str(validate_plan(cv)[:2])]))
            # the crowd pass: private chambers crowded past their floors
            cr0 = crowded(pre)
            cr = __import__("copy").deepcopy(cr0)
            with contextlib.redirect_stdout(io.StringIO()):
                fit_sleepers(cr)
            crc, crex = placement.owner_law(cr0, cr)
            solar0 = next((r for r in cr0["rooms"] if r["key"] == "solar"), None)
            solar1 = next((r for r in cr["rooms"] if r["key"] == "solar"), None)
            want_c = set(c for r in cr0["rooms"] for c in r["owner_cids"])
            have_c = set(c for r in cr["rooms"] for c in r["owner_cids"])
            crowd_tot["private"] += crc["private"]
            crowd_tot["moved"] += sum(len(set(r["owner_cids"]) - set(a["owner_cids"]))
                                      for r, a in zip(cr0["rooms"], cr["rooms"]))
            for what in ("gained", "lost_owner"):
                crowd_tot[what] += crc[what]
                if crc[what]:
                    failures.append((tier, seed, [f"crowd pass sleepers fit {what}: {crc[what]} {crex[what]}"]))
            if solar0 is not None and list(solar1["owner_cids"]) != list(solar0["owner_cids"]):
                crowd_tot["solar_changed"] += 1
                failures.append((tier, seed, [f"crowd pass: the solar's roll {solar0['owner_cids']} -> {solar1['owner_cids']}"]))
            if want_c - have_c:
                crowd_tot["unhoused"] += len(want_c - have_c)
                failures.append((tier, seed, [f"crowd pass: {len(want_c - have_c)} unhoused"]))
            if validate_plan(cr):
                crowd_tot["invalid"] += 1
                failures.append((tier, seed, ["crowd pass: " + str(validate_plan(cr)[:2])]))
            gpieces, gshed, _gl = placement.furnish(cr)
            gc, gex = placement.measure(cr, gpieces, gshed)[:2]
            for what in ("door", "outside", "overlap", "far", "solar_no_map"):
                crowd_tot[what] += gc[what]
                if gc[what]:
                    failures.append((tier, seed, [f"crowd pass placement {what}: {gc[what]} {gex.get(what, [])[:3]}"]))
            for seats, boards in pc["_councils"]:
                council_seats.append(seats)
                # the whole council at the board and the lord at its head
                # (user 2026-11-30: "we need a minimum of 10 seats"); a board
                # is any "...Table" laid there: the long board or, in a drum,
                # the Round Table (castle_placement_audit counts both)
                from db.council_session import SEAT_CAP
                if seats < SEAT_CAP + 1 or boards < 1:
                    failures.append((tier, seed, [f"council seats {seats}, boards {boards}"]))
            for r in plan["rooms"]:
                m = role_min(r["kind"])
                if r["kind"] == "council" and round_council(r):
                    m = role_min("council_round")       # (a drum's round board)
                if m is None:
                    continue
                x1, y1, x2, y2 = r["rect"]
                s_, l_ = sorted((x2 - x1, y2 - y1))
                if s_ + 1e-6 < m[0] or l_ + 1e-6 < m[1]:
                    under_min[(r["kind"], plan.get("archetype") or "legacy")] += 1

        if is_grammar:
            if len(signatures) < 45:
                failures.append((tier, "all", [f"only {len(signatures)}/50 distinct plans"]))
            min_arch = min(2, len(assemble.archetypes_for(tier)))
            if len(archetypes) < min_arch:
                failures.append((tier, "all", [f"only {len(archetypes)} distinct archetypes used, need {min_arch}"]))
            print(f"T{tier}: distinct {len(signatures)}/50, archetypes {dict(archetypes)}, attempts {dict(attempts)}")

    by_tier = {}
    for tier, w, l, n_rooms, top, cap, need in stats:
        by_tier.setdefault(tier, []).append((w, l, n_rooms, top, cap, need))
    for tier, rows in sorted(by_tier.items()):
        avg = [sum(v[i] for v in rows) / len(rows) for i in range(6)]
        print(f"T{tier}: avg {avg[0]:.0f}x{avg[1]:.0f}, {avg[2]:.0f} rooms, "
              f"top z{avg[3]:.0f}, capacity {avg[4]:.0f} vs roster {avg[5]:.0f}")

    print(f"\nPLACEMENT over {len(stats)} plans, {place_tot['pieces']} pieces "
          f"(footprints; all must be 0): in a doorway {place_tot['door']}, "
          f"outside its room {place_tot['outside']}, overlapping {place_tot['overlap']}, "
          f"shed > 1.5 m from its group {place_tot['far']}")
    print(f"BEDS: requested {place_tot['beds_requested']}, placed {place_tot['beds_placed']}, "
          f"lost {place_tot['beds_requested'] - place_tot['beds_placed']}; "
          f"plans whose placed capacity < roster: {capacity_short}")
    if council_seats:
        cs = sorted(council_seats)
        print(f"COUNCILS: {len(cs)}, seats min {cs[0]} median {cs[len(cs) // 2]}, "
              f"under 8: {sum(1 for s in cs if s < 8)}")
    print(f"HORSES: {reason_tot['horses']}, outside a stall {reason_tot['horse_out']}; "
          f"stalls {reason_tot['stalls']}, without a horse {reason_tot['stall_empty']}")
    print(f"SOLARS: {reason_tot['solars']}, without a Map Table {reason_tot['solar_no_map']}")
    print(f"SLEEPERS FIT OWNER LAW: {law_tot['private']} private chambers; given a stranger "
          f"{law_tot['gained']}, emptied of their master {law_tot['lost_owner']} "
          f"{law_ex['gained'][:3]} {law_ex['lost_owner'][:3]}")
    print(f"CRADLE PASS: cradles requested {cradle_tot['cradles_requested']}, placed "
          f"{cradle_tot['cradles_placed']}; solars without a Map Table {cradle_tot['solar_no_map']}; "
          f"given a stranger {cradle_tot['law_gained']}, emptied of their master "
          f"{cradle_tot['law_lost_owner']}; in a doorway {cradle_tot['door']}, outside "
          f"{cradle_tot['outside']}, overlapping {cradle_tot['overlap']}, far {cradle_tot['far']}")
    print(f"CROWD PASS: {crowd_tot['private']} private chambers, {crowd_tot['moved']} sleepers moved; "
          f"given a stranger {crowd_tot['gained']}, emptied of their master {crowd_tot['lost_owner']}, "
          f"solar's roll changed {crowd_tot['solar_changed']}, unhoused {crowd_tot['unhoused']}, "
          f"invalid {crowd_tot['invalid']}; solars without a Map Table {crowd_tot['solar_no_map']}; "
          f"in a doorway {crowd_tot['door']}, outside {crowd_tot['outside']}, "
          f"overlapping {crowd_tot['overlap']}, far {crowd_tot['far']}")
    # Non-fatal (an audit failure would send a plan to the legacy fallback and
    # cost the archetypes their diversity): rooms under what their furniture
    # group needs (strips.role_min), which the furnishing meets with a
    # smaller set.
    by_kind = Counter()
    for (k_, a_), n_ in under_min.items():
        by_kind[k_] += n_
    print(f"ROLE MINIMUM (diagnostic): {sum(under_min.values())} rooms under; by kind "
          f"{dict(by_kind)}; by kind/archetype {dict(sorted(under_min.items()))}")

    if failures:
        print(f"\n{len(failures)} FAILURES (first 10):")
        for tier, seed, issues in failures[:10]:
            print(f"  T{tier} seed {seed}: {issues}")
        sys.exit(1)
    print(f"\nALL {len(stats)} PLANS VALID")


if __name__ == "__main__":
    main()
