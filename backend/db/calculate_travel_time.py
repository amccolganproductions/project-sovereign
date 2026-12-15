import os as _os
import sys as _sys
_BACKEND = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _BACKEND not in _sys.path:
    _sys.path.insert(0, _BACKEND)  # script mode: `from db import X` resolves
#!/usr/bin/env python3
import sys
import os
import argparse
import json

# Ensure db directory is in the path
from db.travel_routing import RouteEngine

def format_time(minutes):
    """Formats minutes into a human-readable days, hours, minutes string."""
    days = int(minutes // 1440)
    rem_min = minutes % 1440
    hours = int(rem_min // 60)
    mins = round(rem_min % 60, 1)
    
    parts = []
    if days > 0:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    if hours > 0:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if mins > 0 or len(parts) == 0:
        parts.append(f"{mins} minute{'s' if mins != 1 else ''}")
        
    return ", ".join(parts)

def main():
    parser = argparse.ArgumentParser(description="Calculate road travel route and travel time between two locations in Project Sovereign.")
    parser.add_argument("--from", "-f", required=True, help="Source location name or ID")
    parser.add_argument("--to", "-t", required=True, help="Target location name or ID")
    parser.add_argument("--mode", "-m", choices=["foot", "mounted"], default="foot", help="Travel mode: 'foot' (default) or 'mounted'")
    parser.add_argument("--json", action="store_true", help="Output raw JSON results")
    
    args = parser.parse_args()
    
    try:
        # Initialize route engine
        engine = RouteEngine()
        
        # Calculate route
        res = engine.get_route_between(getattr(args, "from"), args.to, mode=args.mode)
        
        if not res.get("success"):
            print(f"Error: {res.get('error')}", file=sys.stderr)
            sys.exit(1)
            
        if args.json:
            print(json.dumps(res, indent=2))
            sys.exit(0)
            
        print("=" * 70)
        print(" ROAD TRAVEL ROUTE & TIME CALCULATOR")
        print("=" * 70)
        
        src = res["source"]
        tgt = res["target"]
        
        print(f"Source: {src['name']} ({src['type']})")
        print(f"Target: {tgt['name']} ({tgt['type']})")
        print(f"Travel Mode: {res['mode'].capitalize()}")
        print("-" * 70)
        
        if res.get("same_location"):
            print("Both source and target are the same location! Travel time: 0 minutes.")
            print("=" * 70)
            sys.exit(0)
            
        if res.get("same_settlement"):
            parent = res["parent_settlement"]
            print(f"Local Travel within the same Settlement: {parent['name']} ({parent['type']})")
            print(f"Winding Distance: {res['total_distance_meters']:.1f} meters")
            print(f"Total Travel Time: {format_time(res['total_time_minutes'])}")
            print("=" * 70)
            sys.exit(0)
            
        # Hierarchical segments print
        print("Route segments:")
        for idx, seg in enumerate(res["segments"]):
            print(f"\n[{idx+1}] {seg['description']}")
            
            if seg["type"] == "local_outward":
                print(f"    * Distance: {seg['distance_meters']:.1f} meters")
                print(f"    * Travel Time: {format_time(seg['time_minutes'])}")
                
            elif seg["type"] == "local_inward":
                print(f"    * Distance: {seg['distance_meters']:.1f} meters")
                print(f"    * Travel Time: {format_time(seg['time_minutes'])}")
                
            elif seg["type"] == "overworld_road":
                print(f"    * Road Distance: {seg['distance_overworld_units']:.2f} map units ({seg['distance_km']:.2f} km)")
                print(f"    * Total road segments traversed: {len(seg['steps'])}")
                print(f"    * Travel Time: {format_time(seg['time_minutes'])}")
                print("    * Path details:")
                for step in seg["steps"]:
                    print(f"      - {step['from']} -> {step['to']} via {step['road_type']} ({step['distance_units']:.2f} map units)")
                    
            elif seg["type"] == "overworld_offroad":
                print(f"    * Off-road Distance: {seg['distance_overworld_units']:.2f} map units ({seg['distance_km']:.2f} km)")
                print(f"    * Travel Time: {format_time(seg['time_minutes'])}")
                print(f"    * WARNING: {seg['warning']}")
                
        print("\n" + "-" * 70)
        print(f"TOTAL TRAVEL TIME: {format_time(res['total_time_minutes'])}")
        print(f"Total time in hours: {res['total_time_hours']:.2f} hours ({res['total_time_days']:.2f} active days)")
        print("=" * 70)
        
    except Exception as e:
        print(f"Application Error: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
