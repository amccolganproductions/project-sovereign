"""
Unified character position model (M1 §3).

The design pillar: every NPC has a precise position at every tick, even while
travelling. One record shape resolves across all tiers:

    {"kind": "room",       "room_id": ..., "x": ..., "z": ...}
    {"kind": "settlement", "settlement_id": ..., "x": ..., "z": ...}
    {"kind": "road",       "from": ..., "to": ..., "path": [[x, z], ...],
                           "t": 0..1, "eta_tick": ...}
    {"kind": "node",       "node_id": ...}

The TypeScript mirror lives in game/src/sim/PositionModel.ts — keep the two
in sync. The M3 tick engine will write these records (extending today's
room-id-only character_locations dict in main.py); the world API and renderer
only read them.
"""
import math


def room_position(room_id, x=0.0, z=0.0):
    return {"kind": "room", "room_id": room_id, "x": float(x), "z": float(z)}


def settlement_position(settlement_id, x=0.0, z=0.0):
    return {"kind": "settlement", "settlement_id": settlement_id, "x": float(x), "z": float(z)}


def road_position(from_id, to_id, path, t, eta_tick=None):
    pos = {
        "kind": "road",
        "from": from_id,
        "to": to_id,
        "path": [[float(px), float(pz)] for px, pz in path],
        "t": max(0.0, min(1.0, float(t))),
    }
    if eta_tick is not None:
        pos["eta_tick"] = int(eta_tick)
    return pos


def node_position(node_id):
    return {"kind": "node", "node_id": node_id}


def road_point_at(path, t):
    """
    Arc-length parameterized point along a polyline: t = 0.5 is halfway along
    the road's real distance. Mirrors roadPointAt in PositionModel.ts exactly.
    """
    if not path:
        return (0.0, 0.0)
    if len(path) == 1 or t <= 0:
        return (float(path[0][0]), float(path[0][1]))
    t = min(1.0, float(t))

    cumulative = [0.0]
    total = 0.0
    for i in range(1, len(path)):
        total += math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1])
        cumulative.append(total)
    if total == 0.0:
        return (float(path[0][0]), float(path[0][1]))

    target = t * total
    seg = 1
    while seg < len(cumulative) - 1 and cumulative[seg] < target:
        seg += 1
    seg_start = cumulative[seg - 1]
    seg_len = cumulative[seg] - seg_start
    f = 0.0 if seg_len == 0 else (target - seg_start) / seg_len
    return (
        float(path[seg - 1][0] + (path[seg][0] - path[seg - 1][0]) * f),
        float(path[seg - 1][1] + (path[seg][1] - path[seg - 1][1]) * f),
    )


def resolve_position(position):
    """
    Resolve a position record to (x, z, space, ref) or None for bare nodes
    (whose coordinates come from the location node itself).
    """
    kind = position.get("kind")
    if kind == "room":
        return (position["x"], position["z"], "room", position["room_id"])
    if kind == "settlement":
        return (position["x"], position["z"], "settlement", position["settlement_id"])
    if kind == "road":
        x, z = road_point_at(position["path"], position["t"])
        return (x, z, "world", f"{position['from']}->{position['to']}")
    return None
