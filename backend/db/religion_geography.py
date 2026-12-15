"""
religion_geography.py — paints the faiths across the map at world-gen.

Pure function over the world-builder's in-memory structures (all_titles,
map_edges, map_nodes) — no DB, fully deterministic from the world seed, so
the same seed always yields the same religious map and the painter can be
probed without kuzu.

Shape of the painting:
  - Contiguous homelands, not per-county noise: one seed county per faith
    (farthest-point sampled), grown by round-robin BFS until each faith
    reaches its mix share.
  - The player's realm counties are pre-seeded with the REALM faith — the
    player's choice always wins, even for homeland-less faiths (a Jewish
    realm is the world's one Jewish enclave).
  - Bogomils and Jews never get homelands of their own: Bogomil pockets are
    flipped inside Christendom after the paint; Jewish presence is urban
    (minority rolls + jewish-quarter counties), matching the diaspora.
  - Duchies and kingdoms take the plurality faith of their de-jure counties.

Anchor titles (the player's and liege's) are NEVER painted — world-gen
stamps those from their holders before the painter runs.
"""
import random
import zlib

from db import religion_catalog as catalog


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def has_jewish_quarter(county_node_id):
    """~30% of counties host an urban Jewish community — deterministic per
    county, no storage. Charters and minority rolls both key off this."""
    return h01(f"jq|{county_node_id}") < 0.30


def paint(all_titles, map_edges, map_nodes, seed, mix, realm_faith_id,
          anchor_title_ids, player_county_ids):
    """-> {title_id: religion_id} for every NON-anchor title.

    all_titles: world-builder title dicts (id, tier, capital_id)
    map_edges:  dicts with type BORDERS / CONTAINS between location ids
    map_nodes:  dicts with id, x, y
    mix:        'historical' | 'balanced' | 'monoculture' | 'chaos'
    realm_faith_id:    the liege's (or sovereign player's) faith
    anchor_title_ids:  titles stamped from their holders — skipped here
    player_county_ids: county node ids pre-seeded with the realm faith
    """
    rng = random.Random(zlib.crc32(f"{seed}|faith_paint".encode()))
    realm_faith = catalog.resolve_id(realm_faith_id)

    county_titles = sorted(
        (t for t in all_titles if t["tier"] == "Count" and t.get("capital_id")),
        key=lambda t: t["id"])
    county_ids = [t["capital_id"] for t in county_titles]
    county_set = set(county_ids)
    title_of_county = {t["capital_id"]: t["id"] for t in county_titles}

    coords = {n["id"]: (float(n.get("x") or 0.0), float(n.get("y") or 0.0))
              for n in map_nodes}

    neighbors = {cid: set() for cid in county_ids}
    for e in map_edges:
        if e.get("type") != "BORDERS":
            continue
        a, b = e.get("from"), e.get("to")
        if a in county_set and b in county_set:
            neighbors[a].add(b)
            neighbors[b].add(a)

    duchy_of = {}
    kingdom_of = {}
    for e in map_edges:
        if e.get("type") != "CONTAINS":
            continue
        if e.get("to") in county_set:
            duchy_of[e["to"]] = e["from"]
        else:
            kingdom_of[e["to"]] = e["from"]

    assigned = {}   # county node id -> religion id

    # -- realm counties are the realm faith, always -------------------------
    realm_seeds = [cid for cid in player_county_ids if cid in county_set]
    for cid in realm_seeds:
        assigned[cid] = realm_faith

    if mix == "monoculture":
        for cid in county_ids:
            assigned[cid] = realm_faith
    elif mix == "chaos":
        pool = [r["id"] for r in catalog.wizard_religions()
                if r["id"] not in ("rel_cathar", "rel_jewish")]
        by_duchy = {}
        for cid in county_ids:
            if cid in assigned:
                continue
            d = duchy_of.get(cid) or cid
            if d not in by_duchy:
                by_duchy[d] = pool[int(h01(f"{seed}|chaos|{d}") * len(pool))
                                   % len(pool)]
            assigned[cid] = by_duchy[d]
    else:
        shares = dict(catalog.MIX_SHARES.get(mix) or catalog.MIX_SHARES["historical"])
        # the realm faith always claims at least its enclave; if it has a
        # homeland share, its quota counts the pre-seeded realm counties
        if realm_faith not in shares:
            shares[realm_faith] = 0.0
        n = len(county_ids)
        quota = {rid: max(0, round(s * n)) for rid, s in shares.items()}
        for cid in realm_seeds:
            quota[realm_faith] = max(0, quota[realm_faith] - 1)

        # farthest-point seeds for every homeland faith without one yet
        seeded = {realm_faith: list(realm_seeds)}
        taken = set(realm_seeds)
        for rid in sorted(shares):
            if rid == realm_faith and realm_seeds:
                continue
            best, best_d = None, -1.0
            for cid in county_ids:
                if cid in taken:
                    continue
                if taken:
                    d = min((coords[cid][0] - coords[o][0]) ** 2 +
                            (coords[cid][1] - coords[o][1]) ** 2
                            for o in taken)
                else:
                    d = h01(f"{seed}|first|{cid}")
                if d > best_d:
                    best, best_d = cid, d
            if best is None:
                break
            taken.add(best)
            assigned[best] = rid
            seeded.setdefault(rid, []).append(best)
            quota[rid] = max(0, quota[rid] - 1)

        # round-robin BFS growth to quota
        frontier = {rid: list(seeds) for rid, seeds in seeded.items()}
        alive = True
        while alive:
            alive = False
            for rid in sorted(frontier):
                if quota.get(rid, 0) <= 0:
                    continue
                queue = frontier[rid]
                grown = False
                while queue and not grown:
                    src = queue[0]
                    nbrs = sorted(nb for nb in neighbors.get(src, ())
                                  if nb not in assigned)
                    if not nbrs:
                        queue.pop(0)
                        continue
                    pick = nbrs[int(h01(f"{seed}|grow|{rid}|{src}") * len(nbrs))
                                % len(nbrs)]
                    assigned[pick] = rid
                    queue.append(pick)
                    quota[rid] -= 1
                    grown = True
                    alive = True

        # orphans join their nearest assigned neighbour (BFS rings), else
        # the realm faith
        for cid in county_ids:
            if cid in assigned:
                continue
            ring, seen = [cid], {cid}
            found = None
            while ring and not found:
                nxt = []
                for c in ring:
                    for nb in sorted(neighbors.get(c, ())):
                        if nb in assigned:
                            found = assigned[nb]
                            break
                        if nb not in seen:
                            seen.add(nb)
                            nxt.append(nb)
                    if found:
                        break
                ring = nxt
            assigned[cid] = found or realm_faith

        # -- Bogomil pockets: heresy blooms inside Christendom ---------------
        if h01(f"{seed}|catharpocket") < 0.60:
            christian = [cid for cid in county_ids
                         if cid not in realm_seeds
                         and catalog.get(assigned[cid])["group"] == "christian"
                         and assigned[cid] != "rel_cathar"]
            if christian:
                n_pockets = 1 + int(h01(f"{seed}|catharsize") * 3) % 3
                start = christian[int(h01(f"{seed}|catharseed") * len(christian))
                                  % len(christian)]
                pocket, ring = {start}, [start]
                while len(pocket) < n_pockets and ring:
                    src = ring.pop(0)
                    for nb in sorted(neighbors.get(src, ())):
                        if nb in christian and nb not in pocket and len(pocket) < n_pockets:
                            pocket.add(nb)
                            ring.append(nb)
                for cid in pocket:
                    assigned[cid] = "rel_cathar"

        # -- Moon pockets: the Sisters keep a few small enclaves (user 11-02:
        # pockets, not a homeland). 2-3 pockets of 1-2 counties each, seeded
        # preferably inside pagan lands, never on the realm's own counties
        # and never over a Bogomil pocket. Hash-keyed by the world seed only.
        moon = "rel_matriarchal"
        free = [cid for cid in county_ids
                if cid not in realm_seeds
                and assigned[cid] not in ("rel_cathar", moon)]
        pagan = [cid for cid in free
                 if catalog.get(assigned[cid])["group"] == "pagan"]
        pool_ = pagan if len(pagan) >= 3 else free
        if pool_:
            n_seeds = 2 + int(h01(f"{seed}|moonpockets") * 2) % 2   # 2 or 3
            taken_m = set()
            for k in range(min(n_seeds, len(pool_))):
                cand = [c for c in pool_ if c not in taken_m]
                if not cand:
                    break
                start = cand[int(h01(f"{seed}|moonseed|{k}") * len(cand))
                             % len(cand)]
                size = 1 + int(h01(f"{seed}|moonsize|{k}") * 2) % 2   # 1 or 2
                pocket, ring = {start}, [start]
                while len(pocket) < size and ring:
                    src = ring.pop(0)
                    for nb in sorted(neighbors.get(src, ())):
                        if nb in cand and nb not in pocket and len(pocket) < size:
                            pocket.add(nb)
                            ring.append(nb)
                for cid in pocket:
                    assigned[cid] = moon
                    taken_m.add(cid)

    # -- roll up duchies and kingdoms by de-jure plurality -------------------
    result = {}
    for cid, rid in assigned.items():
        tid = title_of_county.get(cid)
        if tid and tid not in anchor_title_ids:
            result[tid] = rid

    def plurality(member_faiths, fallback):
        if not member_faiths:
            return fallback
        counts = {}
        for r in member_faiths:
            counts[r] = counts.get(r, 0) + 1
        best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        return best[0][0]

    for t in sorted((t for t in all_titles if t["tier"] == "Duke"
                     and t.get("capital_id")), key=lambda x: x["id"]):
        if t["id"] in anchor_title_ids:
            continue
        members = [assigned[cid] for cid, d in duchy_of.items()
                   if d == t["capital_id"] and cid in assigned]
        result[t["id"]] = plurality(members, realm_faith)

    for t in sorted((t for t in all_titles if t["tier"] == "King"
                     and t.get("capital_id")), key=lambda x: x["id"]):
        if t["id"] in anchor_title_ids:
            continue
        member_duchies = [d for d, k in kingdom_of.items()
                          if k == t["capital_id"]]
        members = [assigned[cid] for cid, d in duchy_of.items()
                   if d in member_duchies and cid in assigned]
        result[t["id"]] = plurality(members, realm_faith)

    return result
