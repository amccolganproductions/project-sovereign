"""
Fine positions ("poses") — where exactly a character stands within their
current space, persisted as GameState.poses JSON (the same pattern as
GameState.journeys). A pose:

    {"kind": "room" | "settlement", "ref": node_id,
     "x": float, "z": float, "station": str | None}

Coarse location truth stays in character_locations / LOCATED_IN; the pose is
the sub-node detail. Player pose is always persisted; NPC poses are scene-
transient (the client seeds them deterministically) and need not be stored.
"""
import json


def ensure_column(conn):
    if conn is not None and conn.__dict__.get("_sov_ddl_pose_store"):
        return
    try:
        conn.execute("ALTER TABLE GameState ADD poses STRING DEFAULT ''")
        print("Added GameState.poses column.")
    except Exception:
        pass
    if conn is not None:
        conn.__dict__["_sov_ddl_pose_store"] = True


def load_poses(conn):
    res = conn.execute("MATCH (g:GameState) RETURN g.poses")
    if res.has_next():
        raw = res.get_next()[0]
        try:
            return json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            return {}
    return {}


def save_poses(conn, poses):
    conn.execute("MATCH (g:GameState) SET g.poses = $p", {"p": json.dumps(poses)})


def get_pose(conn, char_id):
    return load_poses(conn).get(char_id)


def set_pose(conn, char_id, pose):
    poses = load_poses(conn)
    poses[char_id] = pose
    save_poses(conn, poses)


def clear_pose(conn, char_id):
    poses = load_poses(conn)
    if char_id in poses:
        del poses[char_id]
        save_poses(conn, poses)
