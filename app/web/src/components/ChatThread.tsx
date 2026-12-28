import * as React from "react";
import Markdown from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import {
  ArrowUpIcon,
  ArrowUpRightIcon,
  ChevronDownIcon,
  ChevronRightIcon,
  CopyIcon,
  ScaleIcon,
  CornerDownRightIcon,
  CpuIcon,
  DownloadIcon,
  FileCheck2Icon,
  FileTextIcon,
  GlobeIcon,
  Loader2Icon,
  LockIcon,
  MessageSquarePlusIcon,
  MoreHorizontalIcon,
  PencilIcon,
  PlusIcon,
  PrinterIcon,
  ShieldCheckIcon,
  SquareIcon,
  Trash2Icon,
} from "lucide-react";
import { toast } from "sonner";
import type { ChatActions } from "@/components/ChatRow";
import { LegalMarkdown } from "@/components/LegalMarkdown";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { busyJobOf, chatKey, type BusyJobRef, type JobSnapshot } from "@/lib/activeJobs";
import {
  fetchJob,
  formatDuration,
  formatModelName,
  formatNumber,
  isMatterDoc,
  itemDocName,
  readerName,
  RequestError,
  startFollowUp,
} from "@/lib/api";
import { CitationButton, linkCitationsInText } from "@/lib/citations";
import { buildCopyText, plainLinks } from "@/lib/copyText";
import type { Scope } from "@/lib/hash-route";
import {
  exportBaseName,
  exportUrl,
  followupExtraQuestion,
  memoDate,
  splitFollowupSection,
  stripLeadingH1,
} from "@/lib/memoLibrary";
import type { ItemDetail, JobEvent, OpenSource, ReaderId, ReaderRound } from "@/lib/types";
import { cn } from "@/lib/utils";

interface ChatThreadProps {
  item?: ItemDetail;
  isLoading: boolean;
  error: Error | null;
  activeReader: ReaderId | null;
  memoPct: string | null;
  sentTotal: number;
  onOpenSource: OpenSource;
  onOpenMemo: () => void;
  onOpenEgress: () => void;
  /** Opens the full list of overrides recorded for this document or matter. */
  onOpenOverrides?: () => void;
  onNewResearch: () => void;
  /** Label for the bottom button: "New research", or "Demo examples" in demo scope. */
  newResearchLabel?: string;
  /** Your own chats take follow-ups; demo items and recorded evaluation runs are read-only. */
  canFollowUp?: boolean;
  /** This chat's unsent text. Kept by the app under chatKey(), so it survives leaving the chat. */
  draft: string;
  onDraftChange: (text: string) => void;
  followUpCallbacks: FollowUpCallbacks;
  /** Jobs asked to stop from anywhere in the app. */
  cancellingJobIds: ReadonlySet<string>;
  onCancelJob: (jobId: string) => void;
  /** Exports are offered in the workspace only. */
  scope: Scope;
  /** Rename and delete, for your own chats. */
  chatActions: ChatActions;
}

/** What following a job needs from the app. */
export interface FollowUpCallbacks {
  /** Reload the item (after a follow-up ends). */
  onRefresh: () => void;
  /** A job ended: reload the list of running jobs. */
  onActiveJobsChange: () => void;
  onFollowUpStarted: (chat: { run: string; model: string; id: string }) => void;
  /** An ending is shown once in the whole app: by whoever marks its job first. */
  markJobHandled: (jobId: string) => void;
  isJobHandled: (jobId: string) => boolean;
  /** Change any chat's unsent text, also one that is no longer open. */
  onSetDraftForChat: (key: string, update: (current: string) => string) => void;
  /** Opens the research that is already running, which this follow-up was refused for. */
  onOpenRunningJob: (job: BusyJobRef) => void;
}

/** Markdown for paper: the app's own links are plain text, so a saved PDF holds no address of this computer. */
function PrintMarkdown({ children }: { children: string }) {
  return (
    <Markdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeSanitize]}>
      {plainLinks(children, { keepEscapes: true })}
    </Markdown>
  );
}

/** The memo as printed or saved as PDF; hidden on screen (see "@media print" in index.css). What a person
 * typed is shown as plain text, never as Markdown. */
const PrintableMemo = React.memo(function PrintableMemo({
  item,
  includePrivacy,
}: {
  item: ItemDetail;
  includePrivacy: boolean;
}) {
  const facts = [
    ["Authority / Matter", itemDocName(item)],
    ["Date", memoDate(item)],
    ["Local model", formatModelName(item.model)],
  ].filter(([, value]) => value);
  const footer = item.export_footer;
  return (
    <div data-print-document className="hidden">
      <header className="mb-6 border-b border-border pb-4">
        <h1 className="mb-3 font-serif text-2xl font-semibold">{item.title || "Legal Research Memo"}</h1>
        <dl className="text-sm">
          {facts.map(([label, value]) => (
            <div key={label} className="flex gap-2">
              <dt className="shrink-0 font-semibold">{label}:</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </header>
      <section className="mb-6 border-b border-border pb-4">
        <h2 className="mb-2 text-base font-semibold">Question</h2>
        <p className="whitespace-pre-wrap text-sm leading-relaxed">{item.question}</p>
      </section>
      <div className="chat-prose">
        <PrintMarkdown>{stripLeadingH1(item.memo)}</PrintMarkdown>
      </div>
      {(item.followups ?? []).map((f) => {
        const { heading, body } = splitFollowupSection(f.section_md);
        return (
          <section key={f.n} className="chat-prose mt-8">
            {heading && <h2>{heading}</h2>}
            {followupExtraQuestion(f) !== null && <p className="whitespace-pre-wrap">{f.message}</p>}
            <PrintMarkdown>{body}</PrintMarkdown>
          </section>
        );
      })}
      {footer && (
        <footer className="mt-8 flex flex-col gap-1.5 border-t border-border pt-3 text-xs text-muted-foreground">
          <p>{footer.verification_note}</p>
          {footer.source_summary && <p>{footer.source_summary}</p>}
          {includePrivacy && <p>{footer.privacy_record}</p>}
        </footer>
      )}
    </div>
  );
});

interface ProgressLine {
  kind: JobEvent["kind"];
  text: string;
}

const RETRY_MS = 3000;

/** Ask the local model a follow-up, and follow its job until it ends. */
function useFollowUp(item: ItemDetail | undefined, callbacks: FollowUpCallbacks) {
  const currentChatKey = item ? chatKey(item.run, item.model, item.id) : null;
  const [running, setRunning] = React.useState(false);
  const [activeJobId, setActiveJobId] = React.useState<string | null>(null);
  const [cancelling, setCancelling] = React.useState(false);
  const [pending, setPending] = React.useState<string | null>(null);
  const [lines, setLines] = React.useState<ProgressLine[]>([]);
  const esRef = React.useRef<EventSource | null>(null);
  const lastEventIdRef = React.useRef(-1);
  const submittingRef = React.useRef(false);      // set at once, so a second Ctrl+Enter cannot slip through
  const currentChatKeyRef = React.useRef<string | null>(null);
  // Read from a ref, so that a redraw of the app never restarts a stream.
  const callbacksRef = React.useRef(callbacks);
  callbacksRef.current = callbacks;

  React.useEffect(() => {
    currentChatKeyRef.current = currentChatKey;
    return () => {
      currentChatKeyRef.current = null;
    };
  }, [currentChatKey]);

  // Leaving this chat drops its stream and progress. React runs every cleanup before any new effect, so this
  // never closes the stream the reconnect below opens for the next chat.
  React.useEffect(
    () => () => {
      esRef.current?.close();
      esRef.current = null;
      setRunning(false);
      setActiveJobId(null);
      setCancelling(false);
      setPending(null);
      setLines([]);
    },
    [currentChatKey]
  );

  const restoreDraft = (ownerKey: string, message: string | undefined) => {
    if (message) callbacksRef.current.onSetDraftForChat(ownerKey, (cur) => (cur.trim() ? cur : message));
  };

  /** The job ended: show how, once, and give the text of a failed or cancelled follow-up back. */
  const settle = (
    jobId: string,
    ownerKey: string,
    status: "done" | "cancelled" | "error",
    message: string | undefined,
    error?: string | null,
    toastError = false
  ) => {
    const cb = callbacksRef.current;
    const already = cb.isJobHandled(jobId);
    cb.markJobHandled(jobId);
    setRunning(false);
    setActiveJobId(null);
    setCancelling(false);
    if (status === "error" && !already) {
      const text = error || "The follow-up failed";
      setLines((prev) => [...prev, { kind: "error", text }]);
      if (toastError) toast.error(text);
    } else {
      setPending(null);
      setLines([]);
    }
    if (!already && status !== "done") restoreDraft(ownerKey, message);
    if (!already && status === "cancelled") toast("Follow-up cancelled");
    cb.onRefresh();
    cb.onActiveJobsChange();
  };

  /** The job is gone from the server without an ending. */
  const interrupted = (jobId: string, ownerKey: string, message: string | undefined) => {
    const cb = callbacksRef.current;
    const already = cb.isJobHandled(jobId);
    cb.markJobHandled(jobId);
    setRunning(false);
    setActiveJobId(null);
    setCancelling(false);
    setPending(null);
    setLines([]);
    if (!already) {
      restoreDraft(ownerKey, message);
      toast.error("Research interrupted — the server may have restarted");
    }
    cb.onRefresh();
    cb.onActiveJobsChange();
  };

  /** Follows the job's events. `isStale` turns true once the chat, or the effect that opened it, is gone. */
  const attach = (jobId: string, ownerKey: string, message: string | undefined, isStale: () => boolean) => {
    const es = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
    esRef.current = es;
    setRunning(true);
    setActiveJobId(jobId);
    setPending(message ?? null);
    const detach = () => {
      es.close();
      if (esRef.current === es) esRef.current = null;
    };
    es.onmessage = (evt) => {
      const n = Number.parseInt(evt.lastEventId, 10);
      if (Number.isFinite(n)) {
        if (n <= lastEventIdRef.current) return;
        lastEventIdRef.current = n;
      }
      const data = JSON.parse(evt.data) as JobEvent;
      const { text } = data;
      if (data.kind === "done" || data.kind === "cancelled" || data.kind === "error") {
        detach();
        settle(jobId, ownerKey, data.kind, message, text);
      } else if (text) {
        setLines((prev) => [...prev, { kind: data.kind, text }]);
      }
    };
    es.onerror = () => {
      // Anything but CLOSED: the browser reconnects by itself, from the last event it saw.
      if (es.readyState !== EventSource.CLOSED || esRef.current !== es) return;
      detach();
      void lookUp(jobId, ownerKey, message, isStale);
    };
  };

  /** Asks the server how the job stands: follow it if it still runs, else show its ending. */
  const lookUp = async (
    jobId: string,
    ownerKey: string,
    message: string | undefined,
    isStale: () => boolean,
    signal?: AbortSignal
  ) => {
    let snapshot: JobSnapshot;
    try {
      snapshot = await fetchJob(jobId, { signal });
    } catch (err) {
      if (isStale()) return;
      if (err instanceof RequestError && err.status === 404) {
        interrupted(jobId, ownerKey, message);
      } else {
        // The server cannot be reached just now.
        window.setTimeout(() => {
          if (!isStale() && esRef.current === null) void lookUp(jobId, ownerKey, message, isStale, signal);
        }, RETRY_MS);
      }
      return;
    }
    if (isStale()) return;
    const text = snapshot.meta.message ?? message;
    if (snapshot.status === "running" || snapshot.status === "cancelling") {
      if (esRef.current !== null) return;
      setCancelling(snapshot.status === "cancelling");
      attach(jobId, ownerKey, text, isStale);
    } else {
      settle(jobId, ownerKey, snapshot.status, text, snapshot.error, true);
    }
  };

  // After a reload, or on coming back to the chat, pick up a follow-up that is still running.
  const itemJob = item?.active_job;
  React.useEffect(() => {
    if (!currentChatKey || !itemJob || esRef.current !== null) return;     // send() is already following it
    if (callbacksRef.current.isJobHandled(itemJob)) {
      callbacksRef.current.onRefresh();
      return;
    }
    let cancelled = false;
    const ac = new AbortController();
    lastEventIdRef.current = -1;
    setLines([]);
    void lookUp(itemJob, currentChatKey, undefined, () => cancelled, ac.signal);
    return () => {
      cancelled = true;
      ac.abort();
      // Only a stream this effect opened can be open here: it did not start while another one was.
      esRef.current?.close();
      esRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the chat and its job alone decide this
  }, [currentChatKey, itemJob]);

  const send = async (message: string) => {
    if (!item || running || submittingRef.current) return;
    submittingRef.current = true;
    const { run, model, id } = item;
    const ownerKey = chatKey(run, model, id);
    try {
      const { job } = await startFollowUp(run, model, id, message);
      callbacksRef.current.onSetDraftForChat(ownerKey, (cur) => (cur.trim() === message ? "" : cur));
      callbacksRef.current.onFollowUpStarted({ run, model, id });
      // Left this chat meanwhile: the sidebar shows the job, and the app announces its ending.
      if (currentChatKeyRef.current !== ownerKey) return;
      lastEventIdRef.current = -1;
      setLines([]);
      setCancelling(false);
      attach(job, ownerKey, message, () => currentChatKeyRef.current !== ownerKey);
    } catch (err) {
      if (currentChatKeyRef.current === ownerKey) setPending(null);
      restoreDraft(ownerKey, message);
      const busy = err instanceof RequestError ? busyJobOf(err.status, err.data) : null;
      toast.error(err instanceof Error ? err.message : "Could not start the follow-up", {
        action: busy
          ? { label: "Open running research", onClick: () => callbacksRef.current.onOpenRunningJob(busy) }
          : undefined,
      });
    } finally {
      submittingRef.current = false;
    }
  };

  return { running, jobId: activeJobId, cancelling, pending, lines, send };
}

export function ChatThread({
  item,
  isLoading,
  error,
  activeReader,
  memoPct,
  sentTotal,
  onOpenSource,
  onOpenMemo,
  onOpenEgress,
  onOpenOverrides,
  onNewResearch,
  newResearchLabel = "New research",
  canFollowUp = false,
  draft,
  onDraftChange,
  followUpCallbacks,
  cancellingJobIds,
  onCancelJob,
  scope,
  chatActions,
}: ChatThreadProps) {
  const [questionExpanded, setQuestionExpanded] = React.useState(false);
  const [traceExpanded, setTraceExpanded] = React.useState(false);
  const [includePrivacy, setIncludePrivacy] = React.useState(false);
  const followUp = useFollowUp(item, followUpCallbacks);

  // Reset collapse states when switching threads, and the privacy record: ticked for one matter, it must not
  // end up in another's export.
  React.useEffect(() => {
    setQuestionExpanded(false);
    setTraceExpanded(false);
    setIncludePrivacy(false);
  }, [item?.run, item?.model, item?.id]);

  // While printing, the page's title is the file name the browser suggests.
  const restoreTitle = React.useRef<(() => void) | null>(null);
  React.useEffect(() => () => restoreTitle.current?.(), []);

  if (isLoading) {
    return (
      <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-5 py-8">
        <div className="ml-auto flex w-3/4 flex-col gap-2 rounded-2xl bg-bubble p-4">
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-4/5" />
        </div>
        <Skeleton className="h-5 w-80" />
        <div className="flex flex-col gap-3">
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-11/12" />
          <Skeleton className="h-4 w-4/5" />
          <Skeleton className="h-4 w-9/12" />
        </div>
      </div>
    );
  }

  if (error || !item) {
    return (
      <div className="mx-auto flex w-full max-w-[760px] flex-col items-center justify-center px-6 py-20 text-center">
        <p className="text-sm text-destructive">
          {error ? error.message : "Could not load this research thread."}
        </p>
      </div>
    );
  }

  const isLongQuestion = item.question.length > 420;
  const readerKey =
    activeReader && item.readers[activeReader]
      ? activeReader
      : Object.keys(item.readers)[0];
  const readerDetail = readerKey ? item.readers[readerKey] : null;
  const rounds: ReaderRound[] = readerDetail
    ? readerDetail.rounds.length > 0
      ? readerDetail.rounds
      : [{ round: 1, reply: readerDetail.markdown, requests: [], resolved: [] }]
    : [];

  const b = item.build || {};
  const u = item.units || {};
  const estTokens = item.doc_chars ? Math.round(item.doc_chars / 4) : null;
  const isChat = item.kind === "chat" || Object.keys(item.readers).length === 0;
  const local = sentTotal === 0;
  const followups = item.followups ?? [];

  const copy = async (text: string, what: string) => {
    try {
      await navigator.clipboard.writeText(text);
      toast.success(`${what} copied`);
    } catch {
      toast.error(`Could not copy ${what.toLowerCase()}`);
    }
  };
  const handleCopyAnswer = (text: string) => copy(text, "Answer");
  const copyQuestionAndMemo = () =>
    copy(buildCopyText({ question: item.question, memo: item.memo, followups }), "Question and memo");

  const canExport = scope === "workspace" && isChat;
  const printMemo = () => {
    restoreTitle.current?.();
    const before = document.title;
    const restore = () => {
      document.title = before;
      window.removeEventListener("afterprint", restore);
      restoreTitle.current = null;
    };
    restoreTitle.current = restore;
    window.addEventListener("afterprint", restore);
    document.title = exportBaseName(item.title || item.question, item.run);
    // Printing stops the page: let the menu close first.
    requestAnimationFrame(() => requestAnimationFrame(() => window.print()));
  };

  const submitFollowUp = (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = draft.trim();
    if (!text || followUp.running) return;
    void followUp.send(text);
  };

  return (
    <div data-print-root className="flex min-h-0 flex-1 flex-col">
      {/* On paper the printable memo below takes this one's place; a run without one prints as it is. */}
      <div data-print-hide={canExport || undefined} className="flex min-h-0 flex-1 flex-col">
      {/* Scrollable chat stream */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-5 pt-7 pb-12">
          {/* Turn 1: User question bubble (Claude Code / ChatGPT / Mistral style) */}
          <div className="flex flex-col items-end gap-1.5">
            <div className="relative w-full max-w-[88%] rounded-2xl bg-bubble px-4 py-3 text-[14.5px] leading-relaxed text-foreground">
              <div
                className={cn(
                  "whitespace-pre-wrap",
                  isLongQuestion && !questionExpanded && "max-h-36 overflow-hidden"
                )}
              >
                {item.question}
              </div>

              {isLongQuestion && !questionExpanded && (
                <div className="pointer-events-none absolute inset-x-0 bottom-8 h-12 bg-gradient-to-t from-bubble to-transparent" />
              )}

              {isLongQuestion && (
                <button
                  type="button"
                  onClick={() => setQuestionExpanded((v) => !v)}
                  className="mt-2 inline-flex cursor-pointer items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground"
                >
                  {questionExpanded ? "Show less" : "Show more"}
                  <ChevronDownIcon
                    className={cn(
                      "size-3.5 transition-transform",
                      questionExpanded && "rotate-180"
                    )}
                  />
                </button>
              )}
            </div>
          </div>

          {/* Inline Local Research Trace (Claude Code activity trace style) */}
          <div className="flex flex-col gap-2">
            <button
              type="button"
              onClick={() => setTraceExpanded((v) => !v)}
              className="group flex w-fit max-w-full cursor-pointer items-center gap-2 rounded-lg py-1 text-left text-xs text-muted-foreground transition-colors hover:text-foreground"
            >
              <LockIcon className="size-3.5 shrink-0 text-local" />
              <span className="min-w-0">
                Read {formatNumber(u.units)} passages locally with {formatModelName(item.model)}
                {local ? (
                  <> · quotes verified ({formatDuration(b.seconds)})</>
                ) : (
                  <>
                    {" "}
                    ({formatDuration(b.seconds)}) ·{" "}
                    <span className="font-mono text-egress">{formatNumber(sentTotal)} chars</span> sent to
                    evaluation readers
                  </>
                )}
              </span>
              <ChevronRightIcon
                className={cn(
                  "size-3.5 shrink-0 transition-transform",
                  traceExpanded && "rotate-90"
                )}
              />
            </button>

            {traceExpanded && (
              <div className="ml-1.5 flex flex-col gap-2.5 border-l border-border pl-4 text-xs">
                <div className="flex items-start gap-2.5">
                  <GlobeIcon className="mt-0.5 size-3.5 shrink-0 text-egress" />
                  <div>
                    <span className="font-medium text-foreground">
                      1. Mapped once by Savant
                    </span>
                    <span className="text-muted-foreground">
                      {" "}
                      —{" "}
                      {isMatterDoc(item.doc)
                        ? `${estTokens ? `~${formatNumber(estTokens)} est. tok` : "full matter"} mapped by Savant (client matter)`
                        : `${estTokens ? `~${formatNumber(estTokens)} est. tok` : "full statute"} indexed for silent overrides & links (public law)`}
                    </span>
                  </div>
                </div>

                <div className="flex items-start gap-2.5">
                  <CpuIcon className="mt-0.5 size-3.5 shrink-0 text-local" />
                  <div>
                    <span className="font-medium text-foreground">
                      2. Read locally on this computer
                    </span>
                    <span className="text-muted-foreground">
                      {" "}
                      — {formatNumber(u.units)} passages across{" "}
                      {formatNumber(u.sections)} sections ({formatNumber(b.calls)}{" "}
                      calls, {formatDuration(b.seconds)})
                    </span>
                  </div>
                </div>

                <div className="flex items-start gap-2.5">
                  <FileCheck2Icon className="mt-0.5 size-3.5 shrink-0 text-local" />
                  <div>
                    <span className="font-medium text-foreground">
                      3. Verified line-for-line by Python
                    </span>
                    <span className="text-muted-foreground">
                      {" "}
                      — {formatNumber(item.memo.length)} chars of verbatim quotes
                      &amp; checked topic labels{memoPct ? ` (${memoPct}% of the document)` : ""}
                    </span>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2 pt-0.5">
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    onClick={onOpenMemo}
                    className="h-6 text-[11px]"
                  >
                    <FileTextIcon data-icon="inline-start" />
                    Read research memo
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    onClick={onOpenEgress}
                    className="h-6 text-[11px]"
                  >
                    <ShieldCheckIcon data-icon="inline-start" />
                    {local
                      ? "Inspect what left (nothing)"
                      : `Inspect what left (${formatNumber(sentTotal)} chars)`}
                  </Button>
                </div>
              </div>
            )}
          </div>

          {/* Your chat: the memo, then each follow-up the local model answered */}
          {isChat && (
            <article className="flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-medium text-foreground">Research memo</h3>
                <div className="flex items-center gap-1.5">
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    onClick={() => copy(plainLinks(item.memo), "Research memo")}
                    className="text-muted-foreground hover:text-foreground"
                  >
                    <CopyIcon data-icon="inline-start" />
                    Copy memo
                  </Button>
                  {canExport && (
                    <DropdownMenu>
                      <DropdownMenuTrigger
                        render={
                          <Button
                            type="button"
                            variant="ghost"
                            size="xs"
                            className="text-muted-foreground hover:text-foreground"
                          />
                        }
                      >
                        <DownloadIcon data-icon="inline-start" />
                        Export
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end" className="w-72">
                        <DropdownMenuItem
                          onClick={() => window.location.assign(exportUrl(item, "docx", includePrivacy))}
                        >
                          <DownloadIcon />
                          Word document (.docx)
                        </DropdownMenuItem>
                        <DropdownMenuItem
                          onClick={() => window.location.assign(exportUrl(item, "md", includePrivacy))}
                        >
                          <FileTextIcon />
                          Markdown (.md)
                        </DropdownMenuItem>
                        <DropdownMenuItem onClick={printMemo}>
                          <PrinterIcon />
                          Print / Save as PDF…
                        </DropdownMenuItem>
                        <DropdownMenuSeparator />
                        <DropdownMenuCheckboxItem
                          checked={includePrivacy}
                          onCheckedChange={(checked) => setIncludePrivacy(checked)}
                        >
                          Include privacy and mapping record
                        </DropdownMenuCheckboxItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  )}
                  {canExport && canFollowUp && (
                    <DropdownMenu>
                      <DropdownMenuTrigger
                        render={
                          <Button
                            type="button"
                            variant="ghost"
                            size="icon-xs"
                            aria-label="Chat options"
                            className="text-muted-foreground hover:text-foreground"
                          />
                        }
                      >
                        <MoreHorizontalIcon />
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end" className="w-36">
                        <DropdownMenuItem onClick={() => chatActions.onRename(item)}>
                          <PencilIcon />
                          Rename…
                        </DropdownMenuItem>
                        <DropdownMenuItem variant="destructive" onClick={() => chatActions.onDelete(item)}>
                          <Trash2Icon />
                          Delete…
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  )}
                  {onOpenOverrides && (
                    <Button type="button" variant="outline" size="xs" onClick={onOpenOverrides}>
                      <ScaleIcon data-icon="inline-start" />
                      Explore overrides
                    </Button>
                  )}
                </div>
              </div>
              <LegalMarkdown content={item.memo} doc={item.doc} mapHash={item.map_hash} onOpenSource={onOpenSource} />
            </article>
          )}

          {isChat &&
            followups.map((f) => (
              <React.Fragment key={`followup-${f.n}`}>
                <div className="flex justify-end">
                  <div className="max-w-[88%] whitespace-pre-wrap rounded-2xl bg-bubble px-4 py-3 text-[14.5px] leading-relaxed text-foreground">
                    {f.message}
                  </div>
                </div>
                <article className="flex flex-col gap-3">
                  <div className="text-xs text-muted-foreground">
                    <span className="font-medium text-foreground">
                      {f.kind === "fetch"
                        ? "Fetched from the document"
                        : f.kind === "documents"
                          ? "Documents in this matter"
                          : "Researched locally"}
                    </span>{" "}
                    ·{" "}
                    {f.kind === "fetch"
                      ? "exact text, found by Python"
                      : f.kind === "documents"
                        ? "listed by Python"
                        : formatModelName(item.model)}
                  </div>
                  <LegalMarkdown content={f.section_md} doc={item.doc} mapHash={f.map_hash} onOpenSource={onOpenSource} />
                </article>
              </React.Fragment>
            ))}

          {isChat && followUp.pending && (
            <div className="flex justify-end">
              <div className="max-w-[88%] whitespace-pre-wrap rounded-2xl bg-bubble px-4 py-3 text-[14.5px] leading-relaxed text-foreground">
                {followUp.pending}
              </div>
            </div>
          )}
          {isChat && (followUp.running || followUp.lines.length > 0) && (
            <div className="flex flex-col gap-1.5" role="status" aria-live="polite">
              {followUp.running && (
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                  <div className="flex items-center gap-2">
                    <Loader2Icon className="size-3.5 animate-spin text-local" />
                    Working on your follow-up locally…
                  </div>
                  {followUp.jobId && (
                    <Button
                      type="button"
                      variant="outline"
                      size="xs"
                      disabled={followUp.cancelling || cancellingJobIds.has(followUp.jobId)}
                      onClick={() => onCancelJob(followUp.jobId!)}
                      className="h-6 gap-1 text-[11px]"
                    >
                      <SquareIcon className="size-2.5" />
                      {followUp.cancelling || cancellingJobIds.has(followUp.jobId) ? "Cancelling…" : "Stop"}
                    </Button>
                  )}
                </div>
              )}
              <ol className="ml-1.5 flex flex-col gap-1 border-l border-border pl-4 font-mono text-xs">
                {followUp.lines.slice(-8).map((l, i) => (
                  <li key={i} className={cn(l.kind === "error" ? "text-destructive" : "text-muted-foreground")}>
                    {l.text}
                  </li>
                ))}
              </ol>
            </div>
          )}

          {isChat && (
            <div className="flex items-center gap-1">
              <Button
                type="button"
                variant="ghost"
                size="xs"
                onClick={copyQuestionAndMemo}
                className="h-7 gap-1.5 text-xs text-muted-foreground hover:text-foreground"
              >
                <CopyIcon data-icon="inline-start" />
                Copy question + memo
              </Button>
            </div>
          )}

          {/* Recorded evaluation: an AI reader (a stand-in for a lawyer) read the memo */}
          {rounds.map((round, idx) => {
            const hasRequests = (round.requests?.length ?? 0) > 0;
            const resolvedMap = new Map(
              (round.resolved || []).map((entry) => [entry.request, entry])
            );

            if (hasRequests) {
              return (
                <div
                  key={`req-round-${round.round ?? idx}`}
                  className="flex flex-col gap-2 rounded-xl border border-border bg-card/60 px-4 py-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
                      <MessageSquarePlusIcon className="size-3.5 text-citation" />
                      Round {round.round ?? idx + 1} ·{" "}
                      Evaluation reader {readerKey ? readerName(readerKey) : ""} asked for{" "}
                      {round.requests.length} follow-up
                      {round.requests.length === 1 ? "" : "s"}
                    </span>
                    {round.prompt_chars != null && (
                      <span className="inline-flex items-center gap-1 font-mono text-[11px] tabular-nums text-egress">
                        <ArrowUpRightIcon className="size-3" />
                        {formatNumber(round.prompt_chars)} chars sent
                      </span>
                    )}
                  </div>

                  <ul className="flex flex-col gap-2 pt-0.5">
                    {round.requests.map((req, rIdx) => {
                      const res = resolvedMap.get(req);
                      const directHits = res?.resolved ?? [];
                      const searchHits = res?.searched ?? [];
                      const allHits = [
                        ...directHits.map((g) => ({
                          key: g.split("~")[0],
                          label: g.split("~")[0],
                        })),
                        ...searchHits.map((g) => ({
                          key: g.split("~")[0],
                          label: `${g.split("~")[0]} (search)`,
                        })),
                      ];

                      return (
                        <li
                          key={rIdx}
                          className="flex flex-col gap-1 border-t border-border/60 pt-2 text-[13px] first:border-t-0 first:pt-0"
                        >
                          <div className="text-foreground/90">
                            <span className="mr-1.5 font-mono text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                              REQUEST
                            </span>
                            {linkCitationsInText(
                              req,
                              item.doc,
                              onOpenSource,
                              `req-${idx}-${rIdx}`
                            )}
                          </div>
                          <div className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
                            <CornerDownRightIcon className="size-3.5 shrink-0 text-local" />
                            {allHits.length > 0 ? (
                              <>
                                <span className="text-local">
                                  Python returned:
                                </span>
                                {allHits.map((hit, hIdx) => (
                                  <CitationButton
                                    key={`${hit.key}-${hIdx}`}
                                    refKey={hit.key}
                                    label={hit.label}
                                    onOpenSource={onOpenSource}
                                  />
                                ))}
                              </>
                            ) : (
                              <span className="italic">
                                Nothing matched in the document
                              </span>
                            )}
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              );
            }

            const answerText = String(round.reply || "").replace(
              /^ANSWER\s*/i,
              ""
            );

            return (
              <article
                key={`ans-round-${round.round ?? idx}`}
                className="flex flex-col gap-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                  <div className="flex items-center gap-2">
                    <span
                      aria-hidden="true"
                      className="flex size-5 items-center justify-center rounded-full border border-border bg-card font-serif text-[11px] font-semibold text-foreground"
                    >
                      §
                    </span>
                    <span className="font-medium text-foreground">
                      Evaluation reader: {readerKey ? readerName(readerKey) : "Reader"}
                    </span>
                    <span>· Round {round.round ?? idx + 1} · from memo alone</span>
                  </div>
                  {round.prompt_chars != null && (
                    <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                      {formatNumber(round.prompt_chars)} chars sent
                    </span>
                  )}
                </div>

                {/* Unboxed clean prose directly on the canvas */}
                <LegalMarkdown
                  content={answerText}
                  doc={item.doc}
                  onOpenSource={onOpenSource}
                />

                {/* ChatGPT / Gemini style minimal icon action strip */}
                <div className="flex items-center gap-1 pt-1">
                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon-xs"
                          onClick={() => handleCopyAnswer(answerText)}
                          aria-label="Copy answer"
                          className="text-muted-foreground hover:text-foreground"
                        />
                      }
                    >
                      <CopyIcon />
                    </TooltipTrigger>
                    <TooltipContent side="bottom">Copy answer</TooltipContent>
                  </Tooltip>

                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          onClick={onOpenMemo}
                          className="h-7 gap-1.5 text-xs text-muted-foreground hover:text-foreground"
                        />
                      }
                    >
                      <FileTextIcon data-icon="inline-start" />
                      Research memo
                    </TooltipTrigger>
                    <TooltipContent side="bottom">
                      View the verified quotes sent to this reader
                    </TooltipContent>
                  </Tooltip>

                  <Tooltip>
                    <TooltipTrigger
                      render={
                        <Button
                          type="button"
                          variant="ghost"
                          size="xs"
                          onClick={onOpenEgress}
                          className="h-7 gap-1.5 text-xs text-muted-foreground hover:text-foreground"
                        />
                      }
                    >
                      <ShieldCheckIcon
                        data-icon="inline-start"
                        className="text-local"
                      />
                      What left this computer
                    </TooltipTrigger>
                    <TooltipContent side="bottom">
                      Audit every byte sent off this machine
                    </TooltipContent>
                  </Tooltip>
                </div>
              </article>
            );
          })}
        </div>
      </div>

      {canFollowUp && isChat ? (
        <div className="shrink-0 px-4 pb-3 pt-1">
          <form
            onSubmit={submitFollowUp}
            className="mx-auto flex w-full max-w-[760px] flex-col gap-1.5 rounded-2xl border border-border bg-composer p-2.5 focus-within:border-ring"
          >
            <div className="flex items-end gap-2">
              <textarea
                value={draft}
                onChange={(e) => onDraftChange(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                    e.preventDefault();
                    submitFollowUp();
                  }
                }}
                rows={2}
                disabled={followUp.running}
                placeholder="Ask a follow-up"
                aria-label="Ask a follow-up"
                className="min-w-0 flex-1 resize-none bg-transparent px-1.5 py-1 text-sm leading-relaxed text-foreground placeholder:text-muted-foreground focus:outline-none disabled:opacity-60"
              />
              <Button
                type="submit"
                size="icon-sm"
                disabled={!draft.trim() || followUp.running}
                aria-label="Send follow-up"
                className="shrink-0 rounded-xl"
              >
                {followUp.running ? <Loader2Icon className="animate-spin" /> : <ArrowUpIcon />}
              </Button>
            </div>
            <div className="flex items-center justify-between gap-2 px-1.5 text-[11px] text-muted-foreground">
              <span className="flex min-w-0 items-center gap-1.5">
                <LockIcon className="size-3 shrink-0 text-local" />
                <span className="truncate">
                  {item.followup_hint ??
                    "Name a provision or put a term in quotes to fetch it; ask anything else to research it."}
                </span>
              </span>
              <button
                type="button"
                onClick={onNewResearch}
                className="shrink-0 cursor-pointer font-medium text-foreground hover:underline"
              >
                {newResearchLabel}
              </button>
            </div>
          </form>
        </div>
      ) : (
      <div className="shrink-0 px-4 pb-3 pt-1">
        <div className="mx-auto flex w-full max-w-[760px] items-center justify-between gap-3 rounded-2xl border border-border bg-composer px-4 py-2.5 text-xs text-muted-foreground">
          <div className="flex min-w-0 items-center gap-2">
            <LockIcon className="size-3.5 shrink-0 text-local" />
            <span className="truncate">
              {isChat
                ? "Click any highlighted citation to read the source provision locally"
                : "Recorded evaluation run · Click any highlighted citation to read the source provision locally"}
            </span>
          </div>
          <Button
            type="button"
            variant="secondary"
            size="xs"
            onClick={onNewResearch}
            className="h-7 shrink-0 rounded-xl px-3 text-xs"
          >
            <PlusIcon data-icon="inline-start" />
            {newResearchLabel}
          </Button>
        </div>
      </div>
      )}
      </div>
      {canExport && <PrintableMemo item={item} includePrivacy={includePrivacy} />}
    </div>
  );
}
