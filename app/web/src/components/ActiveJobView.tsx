import * as React from "react";
import { ArrowUpRightIcon, Loader2Icon, LockIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { eventElapsedSec, formatElapsed, type JobSnapshot } from "@/lib/activeJobs";
import { fetchJob, RequestError } from "@/lib/api";
import type { JobEvent } from "@/lib/types";
import { cn } from "@/lib/utils";

interface ActiveJobViewProps {
  jobId: string;
  /** Jobs asked to stop from anywhere in the app. */
  cancellingJobIds: ReadonlySet<string>;
  onCancelJob: (jobId: string) => void;
  onJobDone: (run: string, model: string, id: string) => void;
  /** The job ended: reload the list of running jobs. */
  onActiveJobsChange: () => void;
  /** This view has shown the job's ending, so nothing else should announce it. */
  markJobHandled: (jobId: string) => void;
  onEditAndAskAgain: (doc: string | undefined, question: string) => void;
  onNewResearch: () => void;
  /** The name to show for a document handle. */
  resolveDocName: (doc: string | undefined) => string;
}

interface LogEntry {
  elapsedSec: number;
  kind: JobEvent["kind"];
  text: string;
}

type Phase = "loading" | "running" | "cancelled" | "error" | "missing";

const RETRY_MS = 3000;

/** A research question while the local model works on it. Leaving this view does not stop the job. */
export function ActiveJobView({
  jobId,
  cancellingJobIds,
  onCancelJob,
  onJobDone,
  onActiveJobsChange,
  markJobHandled,
  onEditAndAskAgain,
  onNewResearch,
  resolveDocName,
}: ActiveJobViewProps) {
  const [phase, setPhase] = React.useState<Phase>("loading");
  const [snapshot, setSnapshot] = React.useState<JobSnapshot | null>(null);
  const [logs, setLogs] = React.useState<LogEntry[]>([]);
  const [nowMs, setNowMs] = React.useState(() => Date.now());
  const esRef = React.useRef<EventSource | null>(null);
  const lastEventIdRef = React.useRef(-1);
  // Read from refs, so that the stream below depends on the job alone.
  const callbacksRef = React.useRef({ onJobDone, onActiveJobsChange, markJobHandled });
  callbacksRef.current = { onJobDone, onActiveJobsChange, markJobHandled };

  React.useEffect(() => {
    let cancelled = false;
    const ac = new AbortController();
    let effectEs: EventSource | null = null;
    let retry: number | undefined;
    lastEventIdRef.current = -1;
    setPhase("loading");
    setSnapshot(null);
    setLogs([]);

    const closeStream = () => {
      effectEs?.close();
      if (esRef.current === effectEs) esRef.current = null;
      effectEs = null;
    };

    const finish = (ending: "done" | "cancelled" | "error" | "missing", result?: JobSnapshot["result"]) => {
      callbacksRef.current.markJobHandled(jobId);
      closeStream();
      callbacksRef.current.onActiveJobsChange();
      if (ending === "done" && result) callbacksRef.current.onJobDone(result.run, result.model, result.id);
      else setPhase(ending === "done" ? "missing" : ending);
    };

    const openStream = (createdAt: number) => {
      if (cancelled || esRef.current !== null) return;
      const es = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
      effectEs = es;
      esRef.current = es;
      es.onmessage = (evt) => {
        const n = Number.parseInt(evt.lastEventId, 10);
        if (Number.isFinite(n)) {
          if (n <= lastEventIdRef.current) return;
          lastEventIdRef.current = n;
        }
        const data = JSON.parse(evt.data) as JobEvent;
        const { text } = data;
        if (text) {
          setLogs((prev) => [...prev, { elapsedSec: eventElapsedSec(data.t, createdAt), kind: data.kind, text }]);
        }
        if (data.kind === "done") {
          finish("done", data.run && data.model && data.id ? { run: data.run, model: data.model, id: data.id } : null);
        } else if (data.kind === "cancelled" || data.kind === "error") {
          finish(data.kind);
        }
      };
      es.onerror = () => {
        // Anything but CLOSED: the browser reconnects by itself, from the last event it saw.
        if (es.readyState !== EventSource.CLOSED || effectEs !== es) return;
        closeStream();
        void load();
      };
    };

    const load = async () => {
      let snap: JobSnapshot;
      try {
        snap = await fetchJob(jobId, { signal: ac.signal });
      } catch (err) {
        if (cancelled) return;
        if (err instanceof RequestError && err.status === 404) finish("missing");
        else retry = window.setTimeout(() => void load(), RETRY_MS);     // the server cannot be reached just now
        return;
      }
      if (cancelled) return;
      setSnapshot(snap);
      if (snap.status === "running" || snap.status === "cancelling") {
        setPhase("running");
        openStream(snap.created_at);
        return;
      }
      if (snap.status === "error") {
        const text = snap.error || "Research failed";
        setLogs((prev) =>
          prev.some((l) => l.kind === "error")
            ? prev
            : [
                ...prev,
                { elapsedSec: eventElapsedSec(snap.finished_at ?? snap.created_at, snap.created_at), kind: "error", text },
              ]
        );
      }
      finish(snap.status, snap.result);
    };

    void load();
    return () => {
      cancelled = true;
      ac.abort();
      window.clearTimeout(retry);
      closeStream();
    };
  }, [jobId]);

  const running = phase === "running";
  React.useEffect(() => {
    if (!running) return;
    setNowMs(Date.now());
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [running]);

  if (phase === "loading") {
    return (
      <div role="status" className="flex flex-1 items-center justify-center gap-2 text-xs text-muted-foreground">
        <Loader2Icon className="size-3.5 animate-spin text-local" />
        Opening research…
      </div>
    );
  }

  if (phase === "missing") {
    return (
      <div className="mx-auto flex w-full max-w-[760px] flex-1 flex-col items-center justify-center gap-4 px-6 py-20 text-center">
        <p className="text-sm text-muted-foreground">
          This research run is no longer available—the server may have restarted.
        </p>
        <Button type="button" variant="outline" size="sm" onClick={onNewResearch}>
          New research
        </Button>
      </div>
    );
  }

  const meta = snapshot?.meta ?? {};
  const question = meta.question ?? meta.message ?? "";
  const cancelling = snapshot?.status === "cancelling" || cancellingJobIds.has(jobId);

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-5 py-8">
        <div className="flex justify-end">
          <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl bg-bubble px-4 py-3 text-[14.5px] leading-relaxed text-foreground">
            {question}
          </div>
        </div>

        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
            <div className="flex min-w-0 items-center gap-2" role="status">
              {running ? (
                <Loader2Icon className="size-3.5 shrink-0 animate-spin text-local" />
              ) : (
                <LockIcon className="size-3.5 shrink-0 text-local" />
              )}
              <span className="min-w-0 truncate">
                {running
                  ? "Building verified research memo locally"
                  : phase === "cancelled"
                    ? "Research cancelled"
                    : "Research failed"}{" "}
                · {meta.doc_title || resolveDocName(meta.doc)}
              </span>
            </div>
            {running && snapshot && (
              <div className="flex shrink-0 items-center gap-2.5">
                <span className="font-mono tabular-nums">{formatElapsed(snapshot.created_at, nowMs)}</span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={cancelling}
                  onClick={() => onCancelJob(jobId)}
                >
                  {cancelling ? "Cancelling…" : "Cancel research"}
                </Button>
              </div>
            )}
          </div>

          <ol className="ml-1.5 flex flex-col gap-1.5 border-l border-border pl-4 font-mono text-xs">
            {logs.map((entry, idx) => (
              <li
                key={idx}
                className={cn(
                  "flex items-start gap-2.5 rounded-md px-2 py-1 leading-relaxed",
                  entry.kind === "egress" && "border border-egress-border bg-egress-subtle text-egress",
                  entry.kind === "stage" && "font-medium text-foreground",
                  entry.kind === "error" && "text-destructive",
                  (entry.kind === "log" || entry.kind === "cancelled") && "text-muted-foreground"
                )}
              >
                <span className="w-9 shrink-0 text-right tabular-nums opacity-60">{entry.elapsedSec}s</span>
                <span className="min-w-0 flex-1 break-words">
                  {entry.kind === "egress" && (
                    <ArrowUpRightIcon className="mr-1 inline size-3.5 align-text-bottom" />
                  )}
                  {entry.text}
                </span>
              </li>
            ))}
          </ol>

          {!running && (
            <div className="flex items-center gap-2 pt-2">
              <Button type="button" size="sm" onClick={() => onEditAndAskAgain(meta.doc, question)}>
                Edit &amp; ask again
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={onNewResearch}>
                New research
              </Button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
