import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import kuzu
import json
import os
import datetime

from db import world_paths

class CustomJSONEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, datetime.date):
            return obj.isoformat()
        return super().default(obj)

def export_db(world_dir=None):
    if world_dir:
        db_path = os.path.join(world_dir, world_paths.DB_FILENAME)
    else:
        db_path = world_paths.db_file()
    if not os.path.exists(db_path):
        print("Database does not exist.")
        return
        
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    
    dump = {"nodes": [], "edges": []}
    
    # 1. Dump all characters
    res = conn.execute("MATCH (c:Character) RETURN c")
    while res.has_next():
        node = res.get_next()[0]
        dump["nodes"].append(node)
        
    res = conn.execute("MATCH (g:GameState) RETURN g")
    while res.has_next():
        node = res.get_next()[0]
        dump["nodes"].append(node)
        
    res = conn.execute("MATCH (r:ReligionNode) RETURN r")
    while res.has_next():
        node = res.get_next()[0]
        dump["nodes"].append(node)
        
    res = conn.execute("MATCH (t:TitleNode) RETURN t")
    while res.has_next():
        node = res.get_next()[0]
        dump["nodes"].append(node)
        
    res = conn.execute("MATCH (l:LandmassNode) RETURN l.id, l.name, l.type, l.x, l.y")
    while res.has_next():
        lid, name, ltype, x, y = res.get_next()
        dump["nodes"].append({"id": lid, "name": name, "type": ltype, "x": x, "y": y})
        
    res = conn.execute("MATCH (n:LocationNode) RETURN n.id, n.name, n.type, n.x, n.y, n.local_x, n.local_y, n.width, n.height, n.z_level, n.polygon, n.footprint, n.blob, n.visual_buildings, n.visual_roads")
    while res.has_next():
        nid, name, ntype, x, y, lx, ly, w, h, zl, poly, fp, blob, bldgs, roads = res.get_next()
        dump["nodes"].append({
            "id": nid, "name": name, "type": ntype, "x": x, "y": y,
            "local_x": lx, "local_y": ly, "width": w, "height": h, "z_level": zl,
            "polygon": json.loads(poly) if poly else None,
            "footprint": fp,
            "blob": json.loads(blob) if blob else None,
            "visual_buildings": json.loads(bldgs) if bldgs else None,
            "visual_roads": json.loads(roads) if roads else None
        })
        
    # 2. Dump Edges
    res = conn.execute("MATCH (a:Character)-[e:IS_PARENT_OF]->(b:Character) RETURN a.name, e, b.name")
    while res.has_next():
        a, e, b = res.get_next()
        dump["edges"].append({"type": "IS_PARENT_OF", "from": a, "to": b})
        
    res = conn.execute("MATCH (a:Character)-[e:OPINION_OF]->(b:Character) RETURN a.name, e.score, b.name")
    while res.has_next():
        a, score, b = res.get_next()
        dump["edges"].append({"type": "OPINION_OF", "from": a, "to": b, "score": score})
        
    res = conn.execute("MATCH (a:Character)-[e:ATTRACTION_TO]->(b:Character) RETURN a.name, e.score, b.name")
    while res.has_next():
        a, score, b = res.get_next()
        dump["edges"].append({"type": "ATTRACTION_TO", "from": a, "to": b, "score": score})
        
    res = conn.execute("MATCH (a:Character)-[e:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN a.name, r.name")
    while res.has_next():
        a, r = res.get_next()
        dump["edges"].append({"type": "FOLLOWS_RELIGION", "from": a, "to": r})
        
    res = conn.execute("MATCH (a:Character)-[e:SECRETLY_FOLLOWS]->(r:ReligionNode) RETURN a.name, r.name")
    while res.has_next():
        a, r = res.get_next()
        dump["edges"].append({"type": "SECRETLY_FOLLOWS", "from": a, "to": r})
        
    res = conn.execute("MATCH (a:Character)-[e:HOLDS_TITLE]->(t:TitleNode) RETURN a.name, t.name")
    while res.has_next():
        a, t = res.get_next()
        dump["edges"].append({"type": "HOLDS_TITLE", "from": a, "to": t})
        
    res = conn.execute("MATCH (t:TitleNode)-[e:STATE_RELIGION]->(r:ReligionNode) RETURN t.name, r.name")
    while res.has_next():
        t, r = res.get_next()
        dump["edges"].append({"type": "STATE_RELIGION", "from": t, "to": r})
        
    res = conn.execute("MATCH (v:TitleNode)-[e:DE_JURE_VASSAL_OF]->(l:TitleNode) RETURN v.name, l.name")
    while res.has_next():
        v, l = res.get_next()
        dump["edges"].append({"type": "DE_JURE_VASSAL_OF", "from": v, "to": l})
        
    res = conn.execute("MATCH (v:TitleNode)-[e:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN v.name, l.name")
    while res.has_next():
        v, l = res.get_next()
        dump["edges"].append({"type": "DE_FACTO_VASSAL_OF", "from": v, "to": l})
        
    res = conn.execute("MATCH (t:TitleNode)-[e:CAPITAL_LOCATION]->(l:LocationNode) RETURN t.name, l.id")
    while res.has_next():
        t, l = res.get_next()
        dump["edges"].append({"type": "CAPITAL_LOCATION", "from": t, "to": l})
        
    res = conn.execute("MATCH (a:LocationNode)-[e:CONTAINS]->(b:LocationNode) RETURN a.id, b.id")
    while res.has_next():
        a, b = res.get_next()
        dump["edges"].append({"type": "CONTAINS", "from": a, "to": b})
        
    res = conn.execute("MATCH (a:LocationNode)-[e:HAS_RIVER]->(b:LocationNode) RETURN a.id, b.id, e.path")
    while res.has_next():
        a, b, path = res.get_next()
        dump["edges"].append({"type": "HAS_RIVER", "from": a, "to": b, "path": json.loads(path) if path else None})
        
    res = conn.execute("MATCH (a:LocationNode)-[e:BORDERS]->(b:LocationNode) RETURN a.id, b.id")
    while res.has_next():
        a, b = res.get_next()
        dump["edges"].append({"type": "BORDERS", "from": a, "to": b})
        
    res = conn.execute("MATCH (a:LocationNode)-[e:PART_OF_LANDMASS]->(b:LandmassNode) RETURN a.id, b.id")
    while res.has_next():
        a, b = res.get_next()
        dump["edges"].append({"type": "PART_OF_LANDMASS", "from": a, "to": b})
        
    res = conn.execute("MATCH (a:LocationNode)-[e:HAS_ROAD]->(b:LocationNode) RETURN a.id, b.id, e.path")
    while res.has_next():
        a, b, path = res.get_next()
        dump["edges"].append({"type": "HAS_ROAD", "from": a, "to": b, "path": json.loads(path) if path else None})
        
    res = conn.execute("MATCH (a:LocationNode)-[e:CONNECTS_TO]->(b:LocationNode) RETURN a.id, b.id, e.locked, e.lock_dc, e.path, coalesce(e.kind, 'normal')")
    while res.has_next():
        a, b, locked, lock_dc, path, kind = res.get_next()
        dump["edges"].append({"type": "CONNECTS_TO", "from": a, "to": b, "locked": locked, "lock_dc": lock_dc, "path": json.loads(path) if path else None, "kind": kind})
        
    if world_dir:
        output_path = os.path.join(world_dir, "realm_dump.json")
    else:
        output_path = world_paths.realm_dump_path()
    with open(output_path, 'w') as f:
        json.dump(dump, f, indent=2, cls=CustomJSONEncoder)
        
    print(f"Exported {len(dump['nodes'])} Nodes and {len(dump['edges'])} Edges to realm_dump.json")
    
    del conn
    del db

if __name__ == "__main__":
    export_db()
