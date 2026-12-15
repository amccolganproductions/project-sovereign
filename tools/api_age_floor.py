"""Bring a CLOSED world up to the romance floor (18).

    backend/.venv/Scripts/python.exe tools/api_age_floor.py --world-dir <dir> [--dry-run]

Callable too: `bring_up(world_dir, dry_run=False)` returns a summary dict (the
backend runs it at boot on a world whose meta.json lacks `"age_floor": 18`).

db/ages.ROMANCE_MIN is 18 in every edition (user, 2026-11-21), but
a world forged under the old floor (16) already holds wives, husbands,
concubines and lovers of 16 and 17 (user, 2026-10-30: "just bump their
ages"). Every living soul in such a bond who is UNDER 18 NOW has the date of
birth moved back so they are 18 today. Only the present is touched: older
souls who were wed at 16 or 17 long ago keep their history (moving them
too reached 300+ souls and broke mothers' ages at their children's births).
Widows, former spouses and anyone in an intimacy deed count as bonds, a moved
soul's birth/naming deed moves with the date, a living parent under 18 moves
too, parents are kept 16+ at every birth (the floor the world was forged
under; a fixpoint over both parents), and ATTRACTION_TO of every soul still
under 18 is pinned to -100. Betrothals of children keep the promise and move the wedding day to the
younger one's 18th birthday.

Also run by tools/make_dist.py --api on the COPIES of the tutorial worlds in
the API distributable; the originals stay as forged.
"""
import argparse
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND = os.path.join(REPO, "backend")
FLOOR = 18
# The bearing floor the OLD world was forged under. History is kept (user
# 11-21: people born before the change keep their real birth history): a
# moved soul's parents must stay 16+ at that birth, as when it was forged;
# births at 16-17 long ago are not re-dated. Raising this to 18 walked the
# whole family line and re-dated ~190 souls of all ages on one test world.
# New births follow the 18 floor through kin_ages.BEAR_MIN.
MOTHER_MIN = 16


def _age(dob, day):
    return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))


def _years_back(d, n):
    try:
        return d.replace(year=d.year - n)
    except ValueError:              # 29 February
        return d.replace(year=d.year - n, day=28)


def _years_on(d, n):
    return _years_back(d, -n)


def bring_up(world_dir, dry_run=False, verbose=False):
    """Bring the CLOSED world in `world_dir` up to FLOOR. Opens world.kuzu
    (read-only when `dry_run`) and closes it again. Returns a summary dict:
    world, today, moved (souls whose date of birth moved), parents_moved,
    betrothals (directed edges whose wedding day moved), young (living souls
    still under FLOOR), deeds (birth/naming deeds that moved), dry_run, lines
    (the report `verbose` prints). Raises when the world cannot be opened or
    holds no game clock (a never-booted world has nobody to move)."""
    world_dir = os.path.abspath(world_dir)
    db_path = os.path.join(world_dir, "world.kuzu")
    if not os.path.isfile(db_path):
        raise FileNotFoundError(f"no world.kuzu in {world_dir}")

    if BACKEND not in sys.path:
        sys.path.insert(0, BACKEND)
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()           # Kuzu Law 12
    import kuzu
    from db import drama_engine as de

    lines = []

    def say(msg):
        lines.append(msg)
        if verbose:
            print(msg)

    db = kuzu.Database(db_path, read_only=dry_run)
    conn = kuzu.Connection(db)
    try:
        if de.now_abs(conn) <= 0:
            raise RuntimeError("the world holds no game clock")
        today = de.date_of_abs(de.now_abs(conn))

        def rows(q, p=None):
            return conn.execute(q, p or {}).get_all()

        # EVERY soul's date of birth, dead or alive: a parent who must move
        # back may be dead, and the fixpoint below walks the whole parent line.
        all_dob = {cid: d for cid, d in rows(
            "MATCH (c:Character) WHERE c.dob IS NOT NULL RETURN c.id, c.dob")}
        living = {cid for (cid,) in rows(
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id")}
        dob = {cid: d for cid, d in all_dob.items() if cid in living}
        names = dict(rows("MATCH (c:Character) RETURN c.id, c.name"))

        # How many years each soul must be moved back (the most any bond asks).
        shift = {}

        def need(cid, years):
            if cid in all_dob and years > 0:
                shift[cid] = max(shift.get(cid, 0), years)

        # Every bond that makes a LIVING soul under FLOOR a problem: marriage,
        # concubinage, lovers, widowhood and a former marriage (the survivor
        # of a young marriage is still a romantic soul on the page), and an
        # intimacy deed they took part in as actor or partner.
        for rel in ("MARRIED_TO", "CONCUBINE_OF", "IS_LOVER", "WIDOW_OF",
                    "FORMER_SPOUSE_OF"):
            for a, b in rows(f"MATCH (a:Character)-[:{rel}]->(b:Character) RETURN a.id, b.id"):
                for cid in (a, b):
                    if cid in dob:
                        need(cid, FLOOR - _age(dob[cid], today))
        for (cid,) in rows(
                "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                "WHERE d.kind = 'intimacy' AND r.role IN ['actor', 'partner'] "
                "RETURN DISTINCT c.id"):
            if cid in dob:
                need(cid, FLOOR - _age(dob[cid], today))
        # A living PARENT under FLOOR (a lover or spouse who died leaves no bond
        # edge behind, but the parent of a child is still a 16-17 year old
        # parent on the page).
        for (cid,) in rows(
                "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) RETURN DISTINCT p.id"):
            if cid in dob:
                need(cid, FLOOR - _age(dob[cid], today))

        # A moved child must still have been born to parents of MOTHER_MIN+
        # (either parent, dead or alive). A parent moved back may in turn push
        # HIS parents, so loop to a fixpoint.
        edges = [(p, c) for p, c in rows(
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) RETURN p.id, c.id")
            if p in all_dob and c in all_dob]
        moved_parents = []
        for _ in range(200):
            changed = False
            for p, c in edges:
                new_c = _years_back(all_dob[c], shift.get(c, 0))
                new_p = _years_back(all_dob[p], shift.get(p, 0))
                at = _age(new_p, new_c)
                # A world-gen pair already under MOTHER_MIN at the birth keeps
                # the gap it had (adoptions, old oddities): never widen a break.
                want = min(MOTHER_MIN, _age(all_dob[p], all_dob[c]))
                if at < want:
                    need(p, shift.get(p, 0) + (want - at))
                    moved_parents.append((names.get(p), names.get(c)))
                    changed = True
            if not changed:
                break
        young_mothers = moved_parents

        say(f"[age-floor] {os.path.basename(world_dir)}: "
              f"{len(shift)} soul(s) moved to {FLOOR}+ (today {today})")
        for cid, yrs in sorted(shift.items(), key=lambda kv: names.get(kv[0]) or ""):
            say(f"  {names.get(cid)}: {_age(all_dob[cid], today)} -> "
                  f"{_age(_years_back(all_dob[cid], yrs), today)}")
        if young_mothers:
            say(f"  {len(young_mothers)} parent(s) moved back with them (to have borne at "
                  f"{MOTHER_MIN}+): {young_mothers[:5]}")

        # Betrothals: the wedding waits for the younger one's 18th birthday.
        moved_bt = []
        for a, b, wd in rows("MATCH (a:Character)-[r:BETROTHED_TO]->(b:Character) RETURN a.id, b.id, r.wed_day"):
            if a not in all_dob or b not in all_dob or wd is None:
                continue
            da = _years_back(all_dob[a], shift.get(a, 0))
            db_ = _years_back(all_dob[b], shift.get(b, 0))
            ready = max(_years_on(da, FLOOR), _years_on(db_, FLOOR))
            if wd < ready:
                moved_bt.append((a, b, ready))
        say(f"  {len(moved_bt) // 2 or len(moved_bt)} betrothal(s) wait for 18 "
              f"({len(moved_bt)} directed edges)")

        # Living souls still under FLOOR after the shifts: no ATTRACTION_TO in
        # or out of them (pinned to -100 below).
        young = sorted(cid for cid in dob
                       if _age(_years_back(dob[cid], shift.get(cid, 0)), today) < FLOOR)
        moved_deeds = 0
        for cid in shift:
            moved_deeds += len(rows(
                "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                "WHERE d.kind IN ['birth', 'naming'] AND r.role = 'child' "
                "RETURN d.id", {"c": cid}))
        say(f"  {len(young)} living soul(s) remain under {FLOOR}: their ATTRACTION_TO "
              f"edges (both ways) are pinned to -100")
        say(f"  {moved_deeds} birth/naming deed(s) of moved souls move with the date of birth")

        summary = {"world": os.path.basename(world_dir), "today": str(today),
                   "moved": len(shift), "parents_moved": len(young_mothers),
                   "betrothals": len(moved_bt), "young": len(young),
                   "deeds": moved_deeds, "dry_run": bool(dry_run), "lines": lines}
        if dry_run:
            return summary
        for cid, yrs in shift.items():
            new_dob = _years_back(all_dob[cid], yrs)
            conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d",
                         {"c": cid, "d": new_dob})
            # The soul's own birth / naming deed is stamped in absolute minutes
            # (ordinal day * 1440 + minute of day): it moves by the same days.
            days = (all_dob[cid] - new_dob).days
            if days:
                conn.execute(
                    "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                    "WHERE d.kind IN ['birth', 'naming'] AND r.role = 'child' "
                    "SET d.minute = d.minute - $m", {"c": cid, "m": days * 1440})
        for a, b, ready in moved_bt:
            conn.execute("MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->(b:Character {id: $b}) "
                         "SET r.wed_day = $d", {"a": a, "b": b, "d": ready})
        for cid in young:
            conn.execute("MATCH (a:Character {id: $c})-[r:ATTRACTION_TO]->(b:Character) "
                         "SET r.score = -100", {"c": cid})
            conn.execute("MATCH (a:Character)-[r:ATTRACTION_TO]->(b:Character {id: $c}) "
                         "SET r.score = -100", {"c": cid})
        say("[age-floor] written")
        return summary
    finally:
        conn.close()
        db.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--world-dir", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    args.world_dir = os.path.abspath(args.world_dir)
    if not os.path.isfile(os.path.join(args.world_dir, "world.kuzu")):
        sys.exit(f"no world.kuzu in {args.world_dir}")
    os.environ["SOVEREIGN_WORLD_DIR"] = args.world_dir
    os.chdir(BACKEND)
    bring_up(args.world_dir, dry_run=args.dry_run, verbose=True)
    meta_path = os.path.join(args.world_dir, "meta.json")
    if not args.dry_run and os.path.isfile(meta_path):
        # Stamp it, so the backend's boot pass never repeats the work.
        import json
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
        meta["age_floor"] = FLOOR
        with open(meta_path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
        os.replace(meta_path + ".tmp", meta_path)
        print(f"[age-floor] meta.json stamped age_floor={FLOOR}")


if __name__ == "__main__":
    main()
