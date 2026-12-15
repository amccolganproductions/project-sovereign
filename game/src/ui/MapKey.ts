import { MARKER_KINDS } from '../world/mapMarkers';
import type { MarkerKind } from '../world/mapMarkers';
import { WAR_STATUS_COLOR, WAR_STATUS_LABEL } from '../world/PoliticalOverlay';
import { iconSvg } from './icons';

/**
 * The map's key: what each marker on the overworld is, drawn the way the
 * marker is built (world/mapMarkers.ts — same silhouettes, same colours).
 * Folds into the atlas leaf beneath the map modes (the left margin of the
 * map screen) and closes to its head line. The overworld tier makes one
 * with the kinds actually on its map and disposes it with the scene;
 * nothing else owns it.
 *
 * Open or folded is remembered per browser — a convenience only, so every
 * storage touch is guarded and a denied storage just means "open".
 */

const OPEN_KEY = 'sovereign:mapKey';

/** Inline glyphs, 24 x 20. Hexes are the models' own (mapMarkers.ts `C`). */
const ICONS: Record<MarkerKind, string> = {
  fort:
    '<rect x="2" y="10" width="4" height="9" fill="#B9AF98"/>' +
    '<polygon points="1.3,10.3 4,6.6 6.7,10.3" fill="#56606E"/>' +
    '<rect x="6" y="8" width="9" height="11" fill="#9C927E"/>' +
    '<rect x="6" y="6.4" width="1.8" height="1.8" fill="#B9AF98"/>' +
    '<rect x="9.6" y="6.4" width="1.8" height="1.8" fill="#B9AF98"/>' +
    '<rect x="13.2" y="6.4" width="1.8" height="1.8" fill="#B9AF98"/>' +
    '<rect x="9.4" y="14" width="2.2" height="5" fill="#2B2016"/>' +
    '<rect x="15" y="5.2" width="5" height="13.8" fill="#B9AF98"/>' +
    '<polygon points="14.2,5.4 17.5,2.2 20.8,5.4" fill="#56606E"/>' +
    '<rect x="17.2" y="0" width="0.6" height="2.4" fill="#6B4B32"/>' +
    '<rect x="17.8" y="0" width="2.6" height="1.4" fill="#E8C95C"/>',
  city:
    '<rect x="1" y="15" width="22" height="4" fill="#9C927E"/>' +
    '<rect x="1" y="14.2" width="22" height="1" fill="#B9AF98"/>' +
    '<rect x="3" y="10.8" width="4" height="4" fill="#E3D5B3"/>' +
    '<polygon points="2.4,11 5,8.4 7.6,11" fill="#A14B36"/>' +
    '<rect x="6.8" y="11.8" width="3.4" height="3" fill="#E3D5B3"/>' +
    '<polygon points="6.4,12 8.5,9.9 10.6,12" fill="#A14B36"/>' +
    '<rect x="10.4" y="7" width="3.2" height="8" fill="#B9AF98"/>' +
    '<polygon points="10.1,7.2 12,0.8 13.9,7.2" fill="#56606E"/>' +
    '<circle cx="12" cy="0.9" r="0.6" fill="#E8C95C"/>' +
    '<rect x="13.6" y="10.2" width="5" height="4.6" fill="#E3D5B3"/>' +
    '<polygon points="13.3,10.4 16.1,7.8 18.9,10.4" fill="#A14B36"/>' +
    '<rect x="18.8" y="11.3" width="3.6" height="3.5" fill="#E3D5B3"/>' +
    '<polygon points="18.3,11.5 20.6,9.2 22.9,11.5" fill="#A14B36"/>',
  town:
    '<rect x="2" y="12" width="5" height="7" fill="#E3D5B3"/>' +
    '<polygon points="1.3,12.2 4.5,8.8 7.7,12.2" fill="#A14B36"/>' +
    '<rect x="6.6" y="14" width="3.6" height="5" fill="#E3D5B3"/>' +
    '<polygon points="6.1,14.2 8.4,11.8 10.7,14.2" fill="#A14B36"/>' +
    '<rect x="10.2" y="6.2" width="3.4" height="12.8" fill="#B9AF98"/>' +
    '<polygon points="9.7,6.4 11.9,2.8 14.1,6.4" fill="#A14B36"/>' +
    '<rect x="14" y="11" width="4.6" height="8" fill="#E3D5B3"/>' +
    '<polygon points="13.3,11.2 16.3,7.9 19.3,11.2" fill="#A14B36"/>' +
    '<rect x="18.8" y="14" width="3.6" height="5" fill="#E3D5B3"/>' +
    '<polygon points="18.3,14.2 20.6,11.8 22.9,14.2" fill="#A14B36"/>',
  village:
    '<rect x="3" y="12.2" width="8" height="6.8" fill="#8A6A48"/>' +
    '<polygon points="1.8,12.6 7,5.8 12.2,12.6" fill="#C09A55"/>' +
    '<rect x="13.2" y="13.6" width="6.4" height="5.4" fill="#8A6A48"/>' +
    '<polygon points="12.2,14 16.4,8.6 20.6,14" fill="#C09A55"/>' +
    '<polygon points="19.8,19 21.6,14.6 23.4,19" fill="#C09A55"/>',
  inn:
    '<rect x="4.4" y="3.6" width="1.8" height="3.4" fill="#6E6554"/>' +
    '<rect x="2" y="10" width="13" height="9" fill="#E3D5B3"/>' +
    '<polygon points="1,10.4 4.6,5.6 12.4,5.6 16,10.4" fill="#5E7448"/>' +
    '<rect x="7.4" y="14" width="2.2" height="5" fill="#2B2016"/>' +
    '<rect x="20.4" y="4.8" width="1.1" height="14.2" fill="#6B4B32"/>' +
    '<rect x="16.6" y="4.8" width="4.8" height="0.9" fill="#6B4B32"/>' +
    '<rect x="16.8" y="7" width="3.2" height="3.2" fill="#E8C95C"/>',
  mine:
    '<polygon points="0.6,19 11,4.2 21.4,19" fill="#7D7466"/>' +
    '<polygon points="15.5,19 19.6,12.2 23.6,19" fill="#6E6554"/>' +
    '<rect x="8.4" y="12.6" width="5.2" height="6.4" fill="#2B2016"/>' +
    '<rect x="7.4" y="12" width="1.3" height="7" fill="#6B4B32"/>' +
    '<rect x="13.3" y="12" width="1.3" height="7" fill="#6B4B32"/>' +
    '<rect x="6.8" y="11.2" width="8.4" height="1.4" fill="#6B4B32"/>' +
    '<polygon points="2.6,19 4.4,16.4 6.2,19" fill="#E8C95C"/>',
  toll:
    '<rect x="3" y="9" width="8" height="10" fill="#9C927E"/>' +
    '<polygon points="2.2,9.2 7,4.4 11.8,9.2" fill="#B0483A"/>' +
    '<rect x="6" y="14.4" width="2.4" height="4.6" fill="#2B2016"/>' +
    '<rect x="6.7" y="0.6" width="0.6" height="4.2" fill="#6B4B32"/>' +
    '<polygon points="7.3,0.6 11,1.8 7.3,3" fill="#B0483A"/>' +
    '<rect x="12" y="12.4" width="1.2" height="6.6" fill="#6B4B32"/>' +
    '<rect x="12.6" y="12.6" width="10.2" height="1.3" fill="#C8A36E"/>' +
    '<rect x="21.6" y="13.4" width="0.9" height="5.6" fill="#6B4B32"/>',
};

function readOpen(): boolean {
  try {
    return localStorage.getItem(OPEN_KEY) !== 'closed';
  } catch {
    return true;
  }
}

function writeOpen(open: boolean): void {
  try {
    localStorage.setItem(OPEN_KEY, open ? 'open' : 'closed');
  } catch {
    /* storage denied — it simply opens next time */
  }
}

export class MapKey {
  private readonly root: HTMLElement;
  private readonly warSection: HTMLElement;

  constructor(parent: HTMLElement, kinds: readonly MarkerKind[]) {
    this.root = document.createElement('div');
    this.root.className = 'map-key';

    const head = document.createElement('button');
    head.className = 'map-key-head';
    head.type = 'button';
    head.setAttribute('aria-expanded', 'true');
    head.innerHTML =
      `<span class="fo-ico">${iconSvg('map-key')}</span><span>Map key</span>` +
      `<span class="map-key-caret fo-ico" aria-hidden="true">${iconSvg('chevron-down')}</span>`;
    this.root.appendChild(head);

    const body = document.createElement('div');
    body.className = 'map-key-body';
    const present = new Set(kinds);
    for (const { kind, label } of MARKER_KINDS) {
      if (!present.has(kind)) continue;
      const row = document.createElement('div');
      row.className = 'map-key-row';
      row.innerHTML =
        `<svg class="map-key-icon" viewBox="0 0 24 20" aria-hidden="true">${ICONS[kind]}</svg>` +
        `<span>${label}</span>`;
      body.appendChild(row);
    }
    this.warSection = document.createElement('div');
    this.warSection.className = 'map-key-war';
    this.warSection.style.cssText = 'display:none;margin-top:6px;padding-top:6px;border-top:1px solid rgba(200,170,110,0.3);';
    const addSwatch = (rgb: [number, number, number] | null, label: string) => {
      const row = document.createElement('div');
      row.className = 'map-key-row';
      const fill = rgb ? `rgb(${rgb.map((v) => Math.round(v * 255)).join(',')})` : 'transparent';
      const border = rgb ? '1px solid rgba(0,0,0,0.35)' : '1px dashed rgba(239,228,200,0.6)';
      row.innerHTML = `<span style="width:12px;height:12px;border-radius:2px;flex:none;margin:0 6px;background:${fill};border:${border};"></span><span>${label}</span>`;
      this.warSection.appendChild(row);
    };
    for (const k of ['own_war', 'besieged', 'occupied', 'contested', 'allied']) {
      addSwatch(WAR_STATUS_COLOR[k], WAR_STATUS_LABEL[k]);
    }
    addSwatch(null, 'No word of it');
    body.appendChild(this.warSection);

    const hint = document.createElement('div');
    hint.className = 'map-key-hint';
    hint.textContent = 'Hover a place to name it · right-click to plan a journey';
    body.appendChild(hint);
    this.root.appendChild(body);

    const apply = (open: boolean) => {
      this.root.classList.toggle('closed', !open);
      head.setAttribute('aria-expanded', String(open));
    };
    apply(readOpen());
    head.addEventListener('click', () => {
      const open = this.root.classList.contains('closed');
      apply(open);
      writeOpen(open);
    });

    parent.appendChild(this.root);
  }

  /** Show or hide the compact War-mode colour key rows. */
  setWarMode(active: boolean): void {
    this.warSection.style.display = active ? '' : 'none';
  }

  dispose(): void {
    this.root.remove();
  }
}
