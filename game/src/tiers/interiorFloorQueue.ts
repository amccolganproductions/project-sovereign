import type { Observer, Scene } from '@babylonjs/core';

export type FloorSliceJob = { kind: 'level'; z: number } | { kind: 'shell' };
export interface FloorSliceStats { slices: number; totalMs: number; maxSliceMs: number; }

/** Priority order: storeysBelow (grade court first, then descending) -> nearest |z - initialLevel| -> deferred shell. */
export function planFloorOrder(
  allLevels: readonly number[], initialLevel: number, gradeLevel: number,
  hasGradeCourt: boolean, deferShell: boolean,
): FloorSliceJob[] {
  const jobs: FloorSliceJob[] = [];
  const below = allLevels.filter((z) => z !== initialLevel && z >= gradeLevel && z < initialLevel).sort((a, b) => b - a);
  if (hasGradeCourt) {
    const gi = below.indexOf(gradeLevel);
    if (gi > 0) { below.splice(gi, 1); below.unshift(gradeLevel); }
  }
  const seen = new Set<number>([initialLevel, ...below]);
  for (const z of below) jobs.push({ kind: 'level', z });
  const rest = allLevels.filter((z) => !seen.has(z)).sort((a, b) => {
    const d = Math.abs(a - initialLevel) - Math.abs(b - initialLevel);
    return d !== 0 ? d : b - a;
  });
  for (const z of rest) jobs.push({ kind: 'level', z });
  if (deferShell) jobs.push({ kind: 'shell' });
  return jobs;
}

/** Pausable/cancellable 1-job-per-frame idle slicer backed by onAfterRenderObservable + setTimeout(0). */
export class FloorSlicePump {
  private readonly queue: FloorSliceJob[] = [];
  private afterRender: Observer<Scene> | null = null;
  private timer: number | null = null;
  private paused = false;
  private disposed = false;
  private startedAt = 0;
  private slices = 0;
  private maxSliceMs = 0;
  private completed = false;

  constructor(
    private readonly scene: Scene,
    private readonly runJob: (job: FloorSliceJob) => void,
    private readonly onComplete?: (stats: FloorSliceStats) => void,
  ) {}

  get pending(): number { return this.queue.length; }

  enqueue(jobs: readonly FloorSliceJob[]): void {
    if (this.disposed) return;
    for (const job of jobs) {
      const has = job.kind === 'shell'
        ? this.queue.some((j) => j.kind === 'shell')
        : this.queue.some((j) => j.kind === 'level' && j.z === job.z);
      if (!has) this.queue.push(job);
    }
    if (this.queue.length > 0 && this.startedAt === 0) this.startedAt = performance.now();
  }

  prioritizeLevel(z: number): void {
    const idx = this.queue.findIndex((j) => j.kind === 'level' && j.z === z);
    if (idx > 0) this.queue.unshift(this.queue.splice(idx, 1)[0]);
  }

  removeLevel(z: number): void {
    const idx = this.queue.findIndex((j) => j.kind === 'level' && j.z === z);
    if (idx >= 0) this.queue.splice(idx, 1);
    this.checkDone();
  }

  removeShell(): void {
    const idx = this.queue.findIndex((j) => j.kind === 'shell');
    if (idx >= 0) this.queue.splice(idx, 1);
    this.checkDone();
  }

  start(): void {
    if (this.disposed || this.paused || this.queue.length === 0 || this.afterRender || this.timer !== null) return;
    if (this.startedAt === 0) this.startedAt = performance.now();
    this.afterRender = this.scene.onAfterRenderObservable.addOnce(() => {
      this.afterRender = null;
      if (this.disposed || this.paused || this.scene.isDisposed) return;
      this.timer = window.setTimeout(() => { this.timer = null; this.step(); }, 0);
    });
  }

  pause(): void { this.paused = true; this.cancelScheduled(); }

  resume(priorityLevel?: number): void {
    if (this.disposed || this.scene.isDisposed) return;
    this.paused = false;
    if (priorityLevel !== undefined) this.prioritizeLevel(priorityLevel);
    if (this.queue.length > 0) this.start();
  }

  flushAll(): void {
    if (this.disposed || this.scene.isDisposed) return;
    this.cancelScheduled();
    while (this.queue.length > 0 && !this.disposed && !this.scene.isDisposed) this.runOne(this.queue.shift()!);
    this.checkDone();
  }

  dispose(): void { this.disposed = true; this.cancelScheduled(); this.queue.length = 0; }

  private cancelScheduled(): void {
    if (this.afterRender) { this.scene.onAfterRenderObservable.remove(this.afterRender); this.afterRender = null; }
    if (this.timer !== null) { window.clearTimeout(this.timer); this.timer = null; }
  }

  private runOne(job: FloorSliceJob): void {
    const t0 = performance.now();
    this.runJob(job);
    const dt = performance.now() - t0;
    this.slices++;
    if (dt > this.maxSliceMs) this.maxSliceMs = dt;
  }

  private step(): void {
    if (this.disposed || this.paused || this.scene.isDisposed) return;
    const job = this.queue.shift();
    if (!job) { this.checkDone(); return; }
    this.runOne(job);
    if (this.queue.length > 0) this.start();
    else this.checkDone();
  }

  private checkDone(): void {
    if (this.completed || this.queue.length > 0 || this.slices === 0) return;
    this.completed = true;
    this.onComplete?.({ slices: this.slices, totalMs: performance.now() - this.startedAt, maxSliceMs: this.maxSliceMs });
  }
}
