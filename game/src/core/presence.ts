/**
 * The ONE client-side door to "am I at/inside this place?" (movement W5).
 *
 * Three tiers used to answer this with three different hud-chain
 * set-membership guesses, and two of them were wrong for keeps and castle
 * grounds — that's where "(You are not in X — use Travel here)" came from
 * while you stood in the bailey. The server walks the containment
 * ancestry; this module just asks it.
 *
 * Deliberately STATELESS — presence changes with every move, and caching
 * here would reintroduce the exact staleness this overhaul killed. A null
 * return means the network failed; callers keep their lenient fallbacks.
 */
import type { BackendAPI } from '../net/BackendAPI';

export interface PresenceInfo {
  node: string;
  present: boolean;
  player_node: string | null;
  player_node_type: string | null;
  chain: string[];
  pose: { kind: string; ref: string; x: number; z: number; station?: string | null } | null;
  pose_valid: boolean;
}

export async function fetchPresence(
  api: BackendAPI,
  nodeId: string,
): Promise<PresenceInfo | null> {
  try {
    return await api.presence(nodeId);
  } catch {
    return null;
  }
}
