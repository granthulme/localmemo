// Research jobs running on the server: what they are, where each is shown, and which endings need a notice.
// No imports, so Node can run its tests directly (app/web/tests/active-jobs.test.mjs).

export interface JobMeta {
  /** The document handle and its title. */
  doc?: string;
  doc_title?: string;
  /** An ask: its question. */
  question?: string;
  /** A follow-up: its message, and the chat it is in (run / model / id). */
  message?: string;
  run?: string;
  id?: string;
  /** An ask: the model's name. A follow-up: the chat's model folder. */
  model?: string;
}

export type JobStatus = "running" | "cancelling" | "done" | "error" | "cancelled";

/** One entry of GET /api/jobs/active. */
export interface ActiveJob {
  id: string;
  kind: "ask" | "followup";
  status: JobStatus;
  /** Seconds since 1970, by the server's clock (this computer's). */
  created_at: number;
  meta: JobMeta;
}

/** GET /api/jobs/<id>. */
export interface JobSnapshot {
  id: string;
  kind: string;
  status: JobStatus;
  created_at: number;
  finished_at: number | null;
  meta: JobMeta;
  result: { run: string; model: string; id: string } | null;
  error?: string | null;
  events_count: number;
}

/** The job named by a 409: the one already running. */
export interface BusyJobRef {
  id: string;
  kind?: string | null;
  meta?: JobMeta;
}

export interface ViewingTarget {
  activeView: string;
  jobId: string | null;
  item: { run: string; model: string; id: string } | null;
}

export function activeAskJobs(jobs: ActiveJob[]): ActiveJob[] {
  return jobs.filter((j) => j.kind === "ask");
}

export function activeFollowupJobs(jobs: ActiveJob[]): ActiveJob[] {
  return jobs.filter((j) => j.kind === "followup");
}

export function chatKey(run: string, model: string, id: string): string {
  return `${run}/${model}/${id}`;
}

/** The chat a follow-up job is in, or null for any other job. */
export function jobChatKey(job: BusyJobRef): string | null {
  const { run, model, id } = job.meta ?? {};
  return job.kind === "followup" && run && model && id ? chatKey(run, model, id) : null;
}

/** The job's own view is open, and shows its ending itself. */
export function isViewingJob(job: BusyJobRef, viewing: ViewingTarget): boolean {
  if (job.kind === "ask") return viewing.activeView === "job" && viewing.jobId === job.id;
  const key = jobChatKey(job);
  const item = viewing.item;
  return key !== null && viewing.activeView === "replay" && item !== null
    && chatKey(item.run, item.model, item.id) === key;
}

export function jobTargetHash(job: BusyJobRef): string {
  if (jobChatKey(job) !== null) {
    const { run, model, id } = job.meta!;
    return `#item=${run}/${model}/${encodeURIComponent(id!)}`;
  }
  return `#job=${encodeURIComponent(job.id)}`;
}

/** The running job a refused request names, or null when it was refused for another reason. */
export function busyJobOf(status: number, data: Record<string, unknown> | undefined): BusyJobRef | null {
  if (status !== 409 || typeof data?.job !== "string") return null;
  return {
    id: data.job,
    kind: typeof data.kind === "string" ? data.kind : null,
    meta: (data.meta ?? {}) as JobMeta,
  };
}

/** "0:42", "5:18". */
export function formatElapsed(createdAtSec: number, nowMs: number): string {
  const s = Math.max(0, Math.floor(nowMs / 1000 - createdAtSec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function eventElapsedSec(eventTimeSec: number, createdAtSec: number): number {
  return Math.max(0, Math.round(eventTimeSec - createdAtSec));
}

export function jobStatusLabel(job: Pick<ActiveJob, "kind" | "status">): string {
  if (job.status === "cancelling") return "Cancelling…";
  return job.kind === "followup" ? "Follow-up" : "Running";
}

/** Jobs that ended since the last look, and that no open view has shown or is about to show. */
export function endedJobsNeedingNotice(
  prevJobs: ActiveJob[],
  currentJobs: ActiveJob[],
  handledIds: ReadonlySet<string>,
  viewing: ViewingTarget
): ActiveJob[] {
  const running = new Set(currentJobs.map((j) => j.id));
  return prevJobs.filter((j) => !running.has(j.id) && !handledIds.has(j.id) && !isViewingJob(j, viewing));
}
