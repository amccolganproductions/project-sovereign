import type { BackendAPI, OverworldPayload } from '../net/BackendAPI';
import { Heightfield } from './Heightfield';

/**
 * Session-lifetime cache of world data. Tier scenes are rebuilt on every
 * entry (doctrine: only one tier resident), but the overworld payload
 * (~2.6 MB) and heightfield (~5.8 MB) are fetched once and shared.
 */
class WorldStore {
  private overworldP?: Promise<OverworldPayload>;
  private heightfieldP?: Promise<Heightfield>;

  overworld(api: BackendAPI): Promise<OverworldPayload> {
    if (!this.overworldP) {
      this.overworldP = api.overworld();
      this.overworldP.catch(() => (this.overworldP = undefined)); // allow retry
    }
    return this.overworldP;
  }

  heightfield(api: BackendAPI): Promise<Heightfield> {
    if (!this.heightfieldP) {
      this.heightfieldP = (async () => {
        const meta = await api.terrainMeta();
        const buf = await api.terrainHeightmap();
        return new Heightfield(
          new Float32Array(buf),
          meta.overworld.width,
          meta.overworld.height,
        );
      })();
      this.heightfieldP.catch(() => (this.heightfieldP = undefined));
    }
    return this.heightfieldP;
  }
}

export const worldStore = new WorldStore();
