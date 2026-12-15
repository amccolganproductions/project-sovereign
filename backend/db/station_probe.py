"""Probe: every role the world can mint resolves to a defensible station.

    .venv\\Scripts\\python.exe db\\station_probe.py

`station_of` is shared by world-gen enrichment (which writes Character.clothing),
the portrait composer (which paints it), the dossier prose and — since the
garment rebuild — the colour a ghost figure's cloak is dyed. A silent slip here
dresses a man wrongly in four places at once, so the vocabulary is pinned.

The roles below are the real ones: ROLE_CATALOG (household_generator),
OCCUPATIONS (placeholder_generator) and the council/court sets
(population_engine). Matching is by SUBSTRING, which is what makes it fragile —
"keeper" is inside "innkeeper", "maid" is inside "chambermaid" — so both the
collisions and the ones that must keep working are asserted together.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from outfit_store import STATIONS, station_kind, station_of  # noqa: E402

# (roles, is_noble, expected station)
CASES = [
    # --- the collision this probe exists for --------------------------------
    # "keeper" is a substring of "innkeeper"; trade must win.
    (["Resident", "Innkeeper"], False, "merchant"),
    (["Resident", "Tavern Keeper"], False, "merchant"),
    (["Resident", "Bathhouse Keeper"], False, "merchant"),
    # ...but a keeper of an actual post is still an officer.
    (["Resident", "Warehouse Keeper"], False, "officer"),
    (["Resident", "Granary Keeper"], False, "officer"),
    (["Resident", "Toll Keeper"], False, "officer"),
    (["Resident", "Keeper of the linen"], False, "officer"),
    # ...and a keeper who works his own place is a commoner (user, 11-01):
    # the lighthouse, and the plain "Keeper" of a wild landmark.
    (["Resident", "Lighthouse Keeper"], False, "commoner"),
    (["Resident", "Keeper"], False, "commoner"),

    # --- substring matches that MUST keep working ---------------------------
    # "maid" inside "chambermaid"/"handmaid"; "cook" inside "under-cook".
    (["Resident", "Chambermaid"], False, "servant"),
    (["Resident", "Handmaid"], False, "servant"),
    (["Resident", "Under-cook"], False, "servant"),
    (["Resident", "Kitchen Boy"], False, "servant"),
    (["Resident", "Page"], False, "servant"),
    (["Resident", "Groom"], False, "servant"),

    # --- office outranks birth for clergy and fighting men -------------------
    (["Resident", "Bishop"], False, "clergy"),
    (["Resident", "Court Chaplain"], True, "clergy"),
    (["Resident", "Shrine Keeper"], False, "clergy"),
    (["Resident", "Marshal"], True, "martial"),
    (["Resident", "Guard Sergeant"], False, "martial"),
    (["Resident", "Household Knight"], False, "martial"),

    # --- civil office, trade, land ------------------------------------------
    (["Resident", "Steward"], False, "officer"),
    (["Resident", "Chancellor"], False, "officer"),
    (["Resident", "Merchant"], False, "merchant"),
    (["Resident", "Guildmaster"], False, "merchant"),
    (["Resident", "Fishmonger"], False, "merchant"),
    (["Resident", "Miller"], False, "commoner"),
    (["Resident", "Farmer"], False, "commoner"),
    (["Resident", "Blacksmith"], False, "commoner"),
    (["Resident"], False, "commoner"),

    # --- birth --------------------------------------------------------------
    (["Resident", "Courtier"], True, "noble"),
    (["Resident", "Lady-in-waiting"], True, "noble"),
]

# station_kind() adds a ruler tier on top and must not disturb anything below it.
KIND_CASES = [
    (["Ruler", "King"], True, "King", "ruler"),
    (["Resident", "Count"], True, "Count", "ruler"),
    (["Consort"], True, None, "ruler"),
    (["Heir"], True, None, "ruler"),
    (["Resident", "Courtier"], True, None, "noble"),
    (["Resident", "Innkeeper"], False, None, "merchant"),
    # A crowned soul in orders, or under arms, keeps the office that shows.
    (["Ruler", "King", "Abbot"], True, "King", "clergy"),
    (["Ruler", "Duke", "Marshal"], True, "Duke", "martial"),
]


def main() -> int:
    bad = 0
    total = 0
    for roles, noble, want in CASES:
        total += 1
        got = station_of(noble, roles)
        if got != want:
            bad += 1
            print(f"  FAIL station_of {roles!r:44} noble={noble!s:5} -> {got!r}, want {want!r}")
    for roles, noble, tier, want in KIND_CASES:
        total += 1
        got = station_kind(noble, roles, tier)
        if got != want:
            bad += 1
            print(f"  FAIL station_kind {roles!r:42} tier={tier!s:6} -> {got!r}, want {want!r}")

    # Every station a resolver can return must be one the wardrobe can dress,
    # or a soul ends up in no clothes at all.
    total += 1
    kinds = {station_kind(n, r, t) for r, n, t, _ in KIND_CASES}
    kinds |= {station_of(n, r) for r, n, _ in CASES}
    unknown = kinds - set(STATIONS) - {"ruler"}
    if unknown:
        bad += 1
        print(f"  FAIL station outside the wardrobe: {sorted(unknown)}")

    # The runner's contract line (run_probes.py reads "N passed, M failed").
    print(f"station_probe {total - bad}/{total}")
    print(f"{total - bad} passed, {bad} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
