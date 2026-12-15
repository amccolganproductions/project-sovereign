/**
 * A KEEP'S CROWN IN THE INTERIOR (Phase B-I): the pure decisions behind the
 * masonry under a raised wall walk, a ladder closet's ladder and the storey
 * picker's names. No Babylon and no imports, so a node script can run them on
 * a crafted case (none of these paths occurs on the test worlds).
 */

type Pt = [number, number];

/** One storey-height band of curtain under a walk edge (InteriorTier cuts
 *  its storey's doors through it and makes the wall pieces). */
export interface CurtainBand {
  /** The storey it stands on. */
  k: number;
  edge: number;
  ax: number; az: number; bx: number; bz: number;
  /** Outward normal (away from the walk's centroid). */
  nx: number; nz: number;
  hDrop: number;
}

/**
 * THE MASONRY UNDER A RAISED WALK (Phase B RB7, fix FB1/FB2). For each edge of
 * the walk's ring at storey `z`, one band per storey from `z - 1` down to
 * `gradeLevel`, stopping, along each stretch of the edge, at the first storey
 * with a room under it (0.3 m in from the ring): a walk over a narrow room is
 * held up there and runs on down over the empty storeys beside it, and no band
 * stands inside a room. A band is that stretch (ax..bx), not the edge. Only the
 * TOP band (k === z - 1) drops 0.04 under the walk's slab (its top would
 * z-fight the tower walls it runs into); a band lower down tops out AT the
 * next storey's floor, where the band over it begins, so the stack has no
 * seam. Every band keeps the half-centimetre tie-break between neighbouring
 * edges (two tops meeting at a turn no cut can square). Never more than 0.045:
 * a lowered wall's top (SILL_HEIGHT less its drop) must stay over the
 * cut-down plinth's (castleDress BATTER.low, 0.5).
 */
export function curtainBands(
  pts: Pt[], centroid: Pt, z: number, gradeLevel: number,
  roomAt: (k: number, x: number, zz: number) => boolean,
): CurtainBand[] {
  const out: CurtainBand[] = [];
  if (z <= gradeLevel || pts.length < 3) return out;
  const [cx, cz] = centroid;
  for (let i = 0; i < pts.length; i++) {
    const [ax, az] = pts[i];
    const [bx, bz] = pts[(i + 1) % pts.length];
    const dx = bx - ax;
    const dz = bz - az;
    const len = Math.hypot(dx, dz);
    if (len < 0.05) continue;
    const midX = (ax + bx) / 2;
    const midZ = (az + bz) / 2;
    let nx = dz / len;
    let nz = -dx / len;
    if ((midX - cx) * nx + (midZ - cz) * nz < 0) { nx = -nx; nz = -nz; }
    const tie = pts.length % 2 === 1 && i === pts.length - 1 ? 0.0025 : 0.005 * (i % 2);
    // The edge in cells of at most 0.25 m, each asked down the storeys from
    // its middle 0.3 m in: `stop[c]` is the storey whose room holds it up
    // (gradeLevel - 1: none). A band runs over the cells still open at k.
    const n = Math.max(1, Math.ceil(len / 0.25));
    const stop: number[] = [];
    for (let c = 0; c < n; c++) {
      const t = (c + 0.5) / n;
      let k = z - 1;
      while (k >= gradeLevel && !roomAt(k, ax + dx * t - nx * 0.3, az + dz * t - nz * 0.3)) k--;
      stop.push(k);
    }
    for (let k = z - 1; k >= gradeLevel; k--) {
      for (let c = 0; c < n;) {
        if (stop[c] >= k) { c++; continue; }
        let e = c;
        while (e < n && stop[e] < k) e++;
        out.push({
          k, edge: i,
          ax: ax + (dx * c) / n, az: az + (dz * c) / n, bx: ax + (dx * e) / n, bz: az + (dz * e) / n,
          nx, nz, hDrop: (k === z - 1 ? 0.04 : 0) + tie,
        });
        c = e;
      }
    }
  }
  return out;
}

/** Where a ladder stands in its room: `su` runs from its head toward its
 *  foot, the head `topOff` back from the room's middle along -su. */
export interface LadderPose {
  sux: number; suz: number;
  runSpan: number; crossSpan: number;
  topOff: number;
  /** The longest run its foot may take and stay off the far wall's face. */
  runMax: number;
}

/**
 * A LADDER'S HEAD GOES ON A WALL WITH NO DOOR IN IT (Phase B RB4, fix FB3).
 * `doors` are the room's doorways ON ITS OWN STOREY (a door to another storey
 * is not in a wall of this room). Each doorway is put on the wall it is
 * nearest, relative to the half-spans (a door on a long side reads as that
 * side's even off centre). An oblong room keeps the stall-house ladder: run
 * along the long axis, foot toward the first doorway off the middle, head on
 * the far end wall; only if that wall has a doorway too does it look further.
 * A near-square closet (spans within 0.25) puts its head opposite its first
 * doorway. Further: the wall opposite each doorway in turn, then any wall
 * without one; four doorways leave the first choice. `inner` is the room's
 * real inner wall face (roomInnerById), absent for a room whose walls stand
 * the 0.17 the stall-house was tuned against: the head stands 5 cm off it,
 * never nearer the outline than 0.18.
 */
export function ladderPose(
  bcx: number, bcz: number, lax: number, laz: number,
  longSpan: number, shortSpan: number, doors: Pt[], inner: number | undefined,
): LadderPose {
  type Wall = 'A+' | 'A-' | 'B+' | 'B-';
  const opp = (w: Wall): Wall => (w[0] + (w[1] === '+' ? '-' : '+')) as Wall;
  const sides: Wall[] = [];
  let firstAlong = 0;
  for (const [x, zz] of doors) {
    const a = (x - bcx) * lax + (zz - bcz) * laz;
    const b = -(x - bcx) * laz + (zz - bcz) * lax;
    if (firstAlong === 0 && Math.abs(a) > 0.05) firstAlong = Math.sign(a);
    if (Math.max(Math.abs(a), Math.abs(b)) < 0.05) continue;
    const ra = Math.abs(a) / Math.max(0.01, longSpan / 2);
    const rb = Math.abs(b) / Math.max(0.01, shortSpan / 2);
    sides.push(ra >= rb ? (a > 0 ? 'A+' : 'A-') : (b > 0 ? 'B+' : 'B-'));
  }
  const cands: Wall[] = [];
  if (Math.abs(longSpan - shortSpan) >= 0.25 || sides.length === 0) cands.push(firstAlong < 0 ? 'A+' : 'A-');
  for (const s of sides) cands.push(opp(s));
  cands.push('A-', 'A+', 'B-', 'B+');
  const head = cands.find((w) => !sides.includes(w)) ?? cands[0];
  // The head on the -su wall: A- (the -la side) is su = +la.
  const sgn = head[1] === '-' ? 1 : -1;
  const alongA = head[0] === 'A';
  const sux = alongA ? lax * sgn : -laz * sgn;
  const suz = alongA ? laz * sgn : lax * sgn;
  const runSpan = alongA ? longSpan : shortSpan;
  const crossSpan = alongA ? shortSpan : longSpan;
  const wallIn = inner === undefined ? 0.18 : Math.max(0.18, inner + 0.05);
  return {
    sux, suz, runSpan, crossSpan,
    topOff: Math.max(0, runSpan / 2 - wallIn),
    runMax: Math.max(0.5, runSpan - 0.5 - 2 * (wallIn - 0.18)),
  };
}

/** What a storey holds, by the rooms on it (stairs not counted). */
export interface StoreyCounts { loft: number; walk: number; other: number }

/**
 * THE PICKER'S NAMES ABOVE GRADE (Phase B RB1, fix FB4). Only the CROWN is
 * named: the storeys above the highest one holding a normal room (never grade
 * itself). A crown storey with a loft is a Loft (battlements and stairs beside
 * it or not); one with walks and no loft is the Battlements. The 2nd is the
 * Upper Loft / Upper Battlements, a 3rd+ "Upper Loft 2", ... Every other
 * storey is "Floor N" with N its place from grade, which is what key N shows
 * (the crown is all above them, so the numbers run on unbroken).
 */
export function storeyNames(aboveGrade: number[], counts: (z: number) => StoreyCounts): Map<number, string> {
  const names = new Map<number, string>();
  let hi = aboveGrade.length > 0 ? aboveGrade[0] : 0;
  for (const z of aboveGrade) if (counts(z).other > 0) hi = Math.max(hi, z);
  const nth = (base: string, n: number): string => (n === 0 ? base : n === 1 ? `Upper ${base}` : `Upper ${base} ${n}`);
  let lofts = 0;
  let walks = 0;
  aboveGrade.forEach((z, i) => {
    const c = counts(z);
    if (z > hi && c.loft > 0) names.set(z, nth('Loft', lofts++));
    else if (z > hi && c.walk > 0) names.set(z, nth('Battlements', walks++));
    else names.set(z, `Floor ${i + 1}`);
  });
  return names;
}
