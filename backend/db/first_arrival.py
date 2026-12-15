"""The first-arrival step of the probe runner's boot.

A game that has just begun is not what a freshly forged world is on disk: the
player's own keep has no interior until the first approach
(main._materialize_fort_interior) and the econ ledger has no counties until the
econ-seed doctor has run.  The runner calls run(main.conn) in the boot child,
after `import main`, so every probe starts from a world in the state of a game
the player has just begun.  Idempotent: an already-played world is untouched.
Only the PLAYER's keep is built; another keep's interior stays the probe's job
(db/fresh_fixtures.py).
"""


def run(main_module):
    conn = main_module.conn
    from db import econ, world_doctors
    from db.household_generator import _fort_around
    out = []
    res = conn.execute("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
    if res.has_next():
        fort = _fort_around(conn, res.get_next()[0])
        if fort:
            import world_api      # (E5d: an estate fort's planning waited for first, holding no lock - never Busy here)
            from db import estate as _est
            try:
                if world_api._estate_ready(fort, 600.0) == "building":
                    raise _est.Busy(fort)
                main_module._materialize_fort_interior(fort)
                out.append(f"player fort {fort}")
            except _est.Busy:
                out.append(f"player fort {fort} skipped (estate building)")
    if not econ.load(conn).get("counties"):
        world_doctors._mig_econ_seed(conn)
        out.append("econ seeded")
    print("[first-arrival] " + (", ".join(out) or "nothing to do"))
