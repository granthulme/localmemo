import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ScanTextIcon } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import {
  fetchOcrStatus,
  OCR_SECTION_ID,
  startOcrInstall,
  takePendingOcrScroll,
} from "@/lib/ocr";
import type { JobEvent } from "@/lib/types";

interface InstallState {
  running: boolean;
  status: string;
  error?: string;
  restartRequired?: boolean;
  done?: boolean;
}

/** Turn on OCR: install its packages into LocalMemo's own Python, following the job (also after a reload). */
function useOcrInstall(activeJob: string | null | undefined) {
  const queryClient = useQueryClient();
  const [state, setState] = React.useState<InstallState | null>(null);
  const esRef = React.useRef<EventSource | null>(null);

  const follow = React.useCallback(
    (job: string) => {
      esRef.current?.close();
      setState({ running: true, status: "Starting…" });
      const es = new EventSource(`/api/jobs/${encodeURIComponent(job)}/events`);
      esRef.current = es;
      es.onmessage = (evt) => {
        const ev = JSON.parse(evt.data) as JobEvent;
        if (ev.kind === "progress" || ev.kind === "stage") {
          setState((s) => ({ ...(s ?? { running: true }), running: true, status: ev.status || ev.text || "" }));
        } else if (ev.kind === "done") {
          es.close();
          esRef.current = null;
          setState({ running: false, status: ev.text ?? "", done: true, restartRequired: ev.restartRequired });
          if (ev.restartRequired) toast.info("OCR is installed. Restart LocalMemo to finish turning it on.");
          else toast.success("OCR is on. Add the files again that needed OCR.");
          void queryClient.invalidateQueries({ queryKey: ["ocr-status"] });
        } else if (ev.kind === "error") {
          es.close();
          esRef.current = null;
          setState({ running: false, status: "", error: ev.text ?? "OCR could not be installed." });
          void queryClient.invalidateQueries({ queryKey: ["ocr-status"] });
        }
      };
      es.onerror = () => {
        if (es.readyState === EventSource.CLOSED) esRef.current = null;
      };
    },
    [queryClient]
  );

  React.useEffect(() => {
    if (activeJob && !esRef.current) follow(activeJob);
  }, [activeJob, follow]);
  React.useEffect(() => () => esRef.current?.close(), []);

  const start = React.useCallback(async () => {
    try {
      const { job } = await startOcrInstall();
      follow(job);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not start the OCR install");
    }
  }, [follow]);

  return { state, start };
}

/** Settings > System & input > OCR: status, and (outside the demo) the button that turns it on. */
export function OcrRow({ demo }: { demo: boolean }) {
  const ref = React.useRef<HTMLDivElement>(null);
  const status = useQuery({ queryKey: ["ocr-status"], queryFn: fetchOcrStatus });
  const { state, start } = useOcrInstall(demo ? null : status.data?.active_job);

  React.useEffect(() => {
    if (takePendingOcrScroll()) ref.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  const st = status.data;
  const on = st?.available;
  const label = !st
    ? "Checking…"
    : on
      ? "On"
      : st.platform_supported
        ? "Off"
        : "Not available";

  return (
    <div id={OCR_SECTION_ID} ref={ref} className="flex scroll-mt-6 items-start gap-2 text-xs">
      <ScanTextIcon className={on ? "size-4 shrink-0 text-local" : "size-4 shrink-0 text-muted-foreground"} />
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="font-medium text-foreground">OCR</div>
            <p className="text-[11.5px] leading-relaxed text-muted-foreground">
              Scanned PDFs and images, read locally
            </p>
          </div>
          <Badge
            variant="outline"
            className={
              on
                ? "border-local-border bg-local-subtle font-mono text-[10px] text-local"
                : "font-mono text-[10px] text-muted-foreground"
            }
          >
            {label}
          </Badge>
        </div>
        {st && !st.platform_supported && (
          <p className="text-muted-foreground">
            OCR can't be installed here: {st.reason}.
          </p>
        )}
        {!demo && st && st.platform_supported && !on && !state?.done && (
          <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={() => void start()}
                disabled={state?.running}
                className="h-8 cursor-pointer rounded-lg border border-border bg-secondary px-3 text-xs font-medium text-secondary-foreground transition-colors hover:bg-accent disabled:cursor-default disabled:opacity-60"
              >
                {state?.running ? "Turning on OCR…" : "Turn on OCR"}
              </button>
              <span className="text-muted-foreground">
                About 400 MB of packages; nothing is sent anywhere after the download.
              </span>
            </div>
            {state?.running && (
              <p className="truncate font-mono text-[11px] text-muted-foreground">{state.status}</p>
            )}
            {state?.error && <p className="whitespace-pre-wrap text-destructive">{state.error}</p>}
          </div>
        )}
        {state?.done && (
          <p className={state.restartRequired ? "text-egress" : "text-local"}>
            {state.restartRequired
              ? "OCR is installed. Restart LocalMemo to finish turning it on, then add the files again that needed OCR."
              : "OCR is on. Add the files again that needed OCR."}
          </p>
        )}
      </div>
    </div>
  );
}
