import type { BuildingPayload, RoomPayload } from '../net/BackendAPI';

/** A soul's room as the spotlight peek answers it (`api.characterRoom`). */
export type SpotlightRoom = { structure_id: string; room_id: string; roster: RoomPayload };

/**
 * Payloads the intro chronicle fetches AHEAD of the reader — each soul's room
 * peek (by cid) and each building (by id) — shared by the chronicle and by
 * InteriorTier, so the camera never waits on the same request twice: the
 * slide after this one is warmed while this one is read, the lord's own keep
 * is asked for once however many slides stand in it, and a reader going back
 * finds the room he left.
 *
 * OPEN only while the chronicle plays (`start` .. `clear`). Shut, it keeps
 * nothing and answers nothing: every ask goes straight to the server, so an
 * answer landing after the chronicle closed can never hand a stale payload to
 * a later visit. A failed ask is forgotten, so the next one asks again —
 * all but a 404 (a soul away from any building), which is its answer.
 */
export const introWarm = {
  open: false,
  rooms: new Map<string, Promise<SpotlightRoom>>(),
  buildings: new Map<string, Promise<BuildingPayload>>(),
  start(): void {
    this.clear();
    this.open = true;
  },
  clear(): void {
    this.open = false;
    this.rooms.clear();
    this.buildings.clear();
  },
  /** The soul's room peek: the warm one, or `ask` (kept while open). */
  room(cid: string, ask: () => Promise<SpotlightRoom>): Promise<SpotlightRoom> {
    return remember(this.open, this.rooms, cid, ask);
  },
  /** The building payload: the warm one, or `ask` (kept while open). */
  building(id: string, ask: () => Promise<BuildingPayload>): Promise<BuildingPayload> {
    return remember(this.open, this.buildings, id, ask);
  },
};

function remember<T>(open: boolean, map: Map<string, Promise<T>>, key: string, ask: () => Promise<T>): Promise<T> {
  const had = open ? map.get(key) : undefined;
  if (had) return had;
  const p = ask();
  if (open) {
    map.set(key, p);
    p.catch((err) => {
      // A soul in no building (404) stays so while the chronicle plays (the
      // world waits on it): kept, so the same 404 is never asked twice.
      if (map.get(key) === p && !/HTTP 404/.test(String(err))) map.delete(key);
    });
  }
  return p;
}
