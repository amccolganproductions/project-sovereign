import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
#!/usr/bin/env python3
import os
import sys
import json
import kuzu

# Set up import path to locate local modules
from db.poi_generator import generate_house_interior

# Adjust this limit to control how many settlements are patched (makes iteration fast!)
MAX_SETTLEMENTS = 1

def patch_interiors():
    db_path = os.path.join(os.path.dirname(__file__), "kuzu_data")
    print(f"Connecting to KuzuDB at {db_path}...")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)

    print("Clearing existing Room, Window, and AssetPoint nodes...")
    conn.execute("MATCH (r:LocationNode) WHERE r.type = 'Room' OR r.type = 'Window' OR r.type = 'AssetPoint' DETACH DELETE r")

    # 1. Fetch active settlements and villages from KuzuDB
    print("Fetching active settlements and villages from KuzuDB...")
    res = conn.execute("MATCH (s:LocationNode) WHERE s.type = 'Settlement' OR s.type = 'Village' RETURN s.id, s.name, s.type, s.blob")
    active_settlements = []
    while res.has_next():
        row = res.get_next()
        try:
            kind = (json.loads(row[3]) if row[3] else {}).get("kind")
        except (TypeError, ValueError, AttributeError):
            kind = None
        active_settlements.append({
            "id": row[0],
            "name": row[1],
            "type": row[2],
            "kind": kind
        })

    print(f"Found {len(active_settlements)} active settlements/villages in KuzuDB.")

    # Sort so we prioritize Cities, then Towns, then Villages for our selection
    def sort_key(s):
        # the stored kind first; an old world's settlement has none (name fallback)
        if s["kind"] == "City" or (not s["kind"] and "City" in s["name"]):
            return 0
        elif s["kind"] == "Town" or (not s["kind"] and "Town" in s["name"]):
            return 1
        return 2
    active_settlements.sort(key=sort_key)

    # Slice to limit count
    selected_settlements = active_settlements[:MAX_SETTLEMENTS]
    selected_ids = {s["id"] for s in selected_settlements}
    print(f"Limiting patching to the following {len(selected_settlements)} settlements/villages:")
    for s in selected_settlements:
        print(f"  - {s['name']} (ID: {s['id']})")

    assets_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "assets", "tier3"))

    total_patched = 0
    total_structures = 0

    for s_meta in selected_settlements:
        sid = s_meta["id"]
        layout_file = os.path.join(assets_dir, f"{sid}_layout.json")
        if not os.path.exists(layout_file):
            print(f"  Layout file not found for {s_meta['name']}. Skipping.")
            continue

        print(f"\nProcessing {s_meta['name']} layout...")
        try:
            with open(layout_file, "r", encoding="utf-8") as f:
                layout = json.load(f)
        except Exception as e:
            print(f"Error loading {layout_file}: {e}")
            continue

        buildings = layout.get("buildings", [])
        patched_counts = {}
        for b in buildings:
            struct_id = b.get("structure_id")
            if not struct_id:
                continue

            b_name = b.get("name", "").lower()
            is_landmark = any(k in b_name for k in [
                "cathedral", "blacksmith", "barber-surgeon", "windmill", "watermill", 
                "monastery", "guildhall", "watchtower", "gatehouse"
            ])
            if not is_landmark:
                cat = "other"
                for k in ["small house", "big house", "large farm"]:
                    if k in b_name:
                        cat = k
                        break
                patched_counts[cat] = patched_counts.get(cat, 0) + 1
                if patched_counts[cat] > 5:
                    continue

            total_structures += 1
            # Retrieve elevation and name from KuzuDB
            res = conn.execute("MATCH (s:LocationNode {id: $sid}) RETURN s.name, s.elevation", {"sid": struct_id})
            if not res.has_next():
                continue

            row = res.get_next()
            s_name = row[0]
            elevation = float(row[1]) if row[1] is not None else 0.0

            w = float(b.get("w", 5.0))
            l = float(b.get("l", 5.0))
            lx = float(b.get("x", 0.0))
            ly = float(b.get("z", 0.0))
            angle = float(b.get("angle", 0.0))

            # Update parent structure dimensions in KuzuDB
            conn.execute("""
                MATCH (s:LocationNode {id: $sid})
                SET s.width = $w, s.height = $l, s.local_x = $lx, s.local_y = $ly
            """, {"sid": struct_id, "w": w, "l": l, "lx": lx, "ly": ly})

            # Procedurally generate interior rooms and windows
            new_nodes = []
            new_edges = []
            generate_house_interior(
                new_nodes, new_edges, struct_id, b.get("name", ""),
                lx, ly, w, l, angle, elevation
            )

            # Inject generated Room/Window nodes
            stmt_node = """
                CREATE (l:LocationNode {
                    id: $id, name: $name, type: $type, x: $x, y: $y, elevation: $elevation,
                    local_x: $local_x, local_y: $local_y, width: $width, height: $height,
                    z_level: $z_level, polygon: $polygon, footprint: '', blob: '',
                    visual_buildings: '', visual_roads: ''
                })
            """
            for n in new_nodes:
                conn.execute(stmt_node, {
                    "id": n["id"], "name": n["name"], "type": n["type"],
                    "x": float(n["x"]), "y": float(n["y"]), "elevation": float(n["elevation"]),
                    "local_x": float(n["local_x"]), "local_y": float(n["local_y"]),
                    "width": float(n["width"]), "height": float(n["height"]),
                    "z_level": int(n["z_level"]), "polygon": n["polygon"]
                })

            # Inject edges
            for e in new_edges:
                if e["type"] == "CONTAINS":
                    conn.execute("""
                        MATCH (a:LocationNode {id: $fid}), (b:LocationNode {id: $tid})
                        CREATE (a)-[:CONTAINS]->(b)
                    """, {"fid": e["from"], "tid": e["to"]})
                elif e["type"] == "CONNECTS_TO":
                    path_str = e.get("path")
                    if path_str is None:
                        path_str = ""
                    conn.execute("""
                        MATCH (a:LocationNode {id: $fid}), (b:LocationNode {id: $tid})
                        CREATE (a)-[:CONNECTS_TO {locked: $locked, lock_dc: $lock_dc, path: $path, kind: $kind}]->(b)
                    """, {
                        "fid": e["from"],
                        "tid": e["to"],
                        "locked": e.get("locked", False),
                        "lock_dc": int(e.get("lock_dc", 0)),
                        "path": path_str,
                        "kind": e.get("kind") or "normal"
                    })

            total_patched += 1

    print(f"\nSuccessfully updated dimensions and generated interiors for {total_patched} of {total_structures} structures across {MAX_SETTLEMENTS} selected settlements.")

    # Explicitly close connection/db to ensure changes are flushed
    del conn
    del db
    import gc
    gc.collect()

    print("Database patching completed successfully!")

if __name__ == "__main__":
    patch_interiors()
