import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
import sys
import os

from db.map_generator import MapGenerator
from db.export_terrain import export_terrain_data

if __name__ == "__main__":
    print("Generating Map Nodes...")
    mg = MapGenerator(width=1600, height=900, num_counties=100, num_duchies=10, num_kingdoms=2)
    map_nodes, map_edges = mg.generate()
    
    print("Exporting to Godot assets...")
    export_terrain_data(mg, map_nodes)
    print("Done!")
