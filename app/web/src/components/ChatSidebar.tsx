import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  BookOpenIcon,
  ChevronRightIcon,
  FolderPlusIcon,
  Loader2Icon,
  LockIcon,
  MoonIcon,
  PanelLeftCloseIcon,
  PlusIcon,
  SearchIcon,
  SettingsIcon,
  SquareIcon,
  SunIcon,
  XIcon,
} from "lucide-react";
import { ChatRow, type ChatActions } from "@/components/ChatRow";
import { LocalMemoLogo } from "@/components/LocalMemoLogo";
import { MatterRow, type MatterActions } from "@/components/MatterRow";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { formatElapsed, isViewingJob, jobStatusLabel, type ActiveJob, type ViewingTarget } from "@/lib/activeJobs";
import { isMatterDoc, searchMemos } from "@/lib/api";
import type { Scope, SelectedItemRef } from "@/lib/hash-route";
import { pinnedFirst, type Matter } from "@/lib/matters";
import { displayChatTitle } from "@/lib/memoLibrary";
import type {
  EnvironmentInfo,
  RunGroup,
  RunItemSummary,
  SearchHit,
} from "@/lib/types";
import { shortRunDate } from "@/lib/recents";
import { activeModel, hasModel } from "@/lib/setupRows";
import { cn } from "@/lib/utils";

interface ChatSidebarProps {
  runs: RunGroup[];
  isLoading: boolean;
  error: Error | null;
  activeView: "ask" | "replay" | "matter" | "settings" | "demo" | "job";
  /** Research running now, shown above the matters. */
  activeJobs: ActiveJob[];
  /** The job whose own page is open. */
  viewingJobId: string | null;
  cancellingJobIds: ReadonlySet<string>;
  onSelectActiveJob: (job: ActiveJob) => void;
  onCancelJob: (jobId: string) => void;
  /** In demo scope the Matters section is hidden and "New research" opens the demo examples. */
  scope: Scope;
  selectedItem: SelectedItemRef | null;
  activeMatterId: string | null;
  clientMatters: Matter[];
  publicAuthorities: Matter[];
  env?: EnvironmentInfo;
  /** The model picked in Settings ("" follows the server's default). */
  localModel?: string;
  theme: "light" | "dark";
  onToggleTheme: () => void;
  onOpenSettings: () => void;
  onNewResearch: () => void;
  onOpenNewMatter: () => void;
  onSelectMatter: (matter: Matter) => void;
  matterActions: MatterActions;
  chatActions: ChatActions;
  onSelectItem: (item: RunItemSummary) => void;
  /** The name to show for an item's document or matter. */
  resolveDocName: (doc: string | undefined) => string;
  onCollapse: () => void;
}

/** The server's matches for a search over saved memos, once typing has paused; null until they arrive. */
function useMemoSearch(query: string, enabled: boolean): SearchHit[] | null {
  const [settled, setSettled] = React.useState("");
  React.useEffect(() => {
    const timer = window.setTimeout(() => setSettled(query), 200);
    return () => window.clearTimeout(timer);
  }, [query]);
  const ready = enabled && settled === query;
  const { data } = useQuery({
    queryKey: ["search", settled],
    queryFn: () => searchMemos(settled),
    enabled: ready,
    staleTime: 0,
  });
  return ready && data ? data.results : null;
}

interface InProgressProps {
  jobs: ActiveJob[];
  viewing: ViewingTarget;
  cancellingJobIds: ReadonlySet<string>;
  resolveDocName: (doc: string | undefined) => string;
  onSelect: (job: ActiveJob) => void;
  onCancel: (jobId: string) => void;
}

/** Research running now. Its own component, so that the clock redraws these rows only. */
function InProgress({ jobs, viewing, cancellingJobIds, resolveDocName, onSelect, onCancel }: InProgressProps) {
  const [nowMs, setNowMs] = React.useState(() => Date.now());
  React.useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <div className="flex flex-col gap-0.5">
      <div className="px-2.5 py-1 text-[11px] font-medium text-sidebar-foreground/60">In progress</div>
      {jobs.map((job) => {
        const cancelling = job.status === "cancelling" || cancellingJobIds.has(job.id);
        const active = isViewingJob(job, viewing);
        const text = job.meta.question ?? job.meta.message ?? "";
        return (
          <div
            key={job.id}
            className={cn(
              "flex items-center rounded-lg pr-1.5 transition-colors",
              active
                ? "bg-sidebar-accent text-sidebar-accent-foreground"
                : "text-sidebar-foreground/85 hover:bg-sidebar-accent/55 hover:text-sidebar-accent-foreground"
            )}
          >
            <button
              type="button"
              onClick={() => onSelect(job)}
              aria-current={active ? "true" : undefined}
              title={text}
              className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 py-1.5 pl-2.5 text-left text-[13px]"
            >
              <Loader2Icon className="size-3.5 shrink-0 animate-spin text-local" />
              <span className="flex min-w-0 flex-1 flex-col">
                <span className={cn("w-full truncate", active && "font-medium")}>{displayChatTitle({ question: text })}</span>
                <span className="w-full truncate text-[11px] text-sidebar-foreground/55">
                  {jobStatusLabel(cancelling ? { ...job, status: "cancelling" } : job)} ·{" "}
                  <span className="tabular-nums">{formatElapsed(job.created_at, nowMs)}</span> ·{" "}
                  {job.meta.doc_title || resolveDocName(job.meta.doc)}
                </span>
              </span>
            </button>
            <Button
              type="button"
              variant="ghost"
              size="icon-xs"
              disabled={cancelling}
              onClick={() => onCancel(job.id)}
              aria-label="Cancel research"
              title="Cancel research"
              className="shrink-0 text-sidebar-foreground/65 hover:text-sidebar-accent-foreground"
            >
              <SquareIcon />
            </Button>
          </div>
        );
      })}
    </div>
  );
}

export function ChatSidebar({
  runs,
  isLoading,
  error,
  activeView,
  activeJobs,
  viewingJobId,
  cancellingJobIds,
  onSelectActiveJob,
  onCancelJob,
  scope,
  selectedItem,
  activeMatterId,
  clientMatters,
  publicAuthorities,
  env,
  localModel = "",
  theme,
  onToggleTheme,
  onOpenSettings,
  onNewResearch,
  onOpenNewMatter,
  onSelectMatter,
  matterActions,
  chatActions,
  onSelectItem,
  resolveDocName,
  onCollapse,
}: ChatSidebarProps) {
  const [query, setQuery] = React.useState("");
  const [showArchived, setShowArchived] = React.useState(false);
  const archived = clientMatters.filter((m) => m.archived);

  const trimmedQuery = query.trim();
  const hits = useMemoSearch(trimmedQuery, scope === "workspace" && trimmedQuery.length >= 2);

  // Until the server answers, filter by what the page already has, so the list never goes blank.
  const recentItems = React.useMemo(() => {
    if (hits) {
      return hits.map((hit): { item: RunItemSummary; hit?: SearchHit } => ({
        item: { ...hit, title: hit.title ?? undefined, set: "live" },
        hit,
      }));
    }
    const q = trimmedQuery.toLowerCase();
    const list: { item: RunItemSummary; hit?: SearchHit }[] = [];
    for (const run of runs) {
      for (const it of run.items) {
        const texts =
          scope === "demo" ? [it.question] : [displayChatTitle(it), it.question, resolveDocName(it.doc)];
        if (q && !texts.some((t) => t.toLowerCase().includes(q))) continue;
        list.push({ item: it });
      }
    }
    return list;
  }, [runs, trimmedQuery, hits, scope, resolveDocName]);

  const model = env ? activeModel(env, localModel) : "";
  const localReady = Boolean(
    env && env.ollama === "running" && hasModel(env.local_models, model)
  );

  return (
    <aside data-print-hide className="flex h-full w-64 shrink-0 flex-col border-r border-sidebar-border bg-sidebar select-none">
      {/* Brand + collapse */}
      <div className="flex h-12 shrink-0 items-center justify-between px-3">
        <button
          type="button"
          onClick={onNewResearch}
          className="flex cursor-pointer items-center gap-2 rounded-md px-1 py-1 text-left transition-colors hover:bg-sidebar-accent"
        >
          <LocalMemoLogo className="size-5 shrink-0 text-sidebar-foreground" />
          <span
            className="font-wordmark text-[1.03rem] font-medium tracking-[-0.01em] text-sidebar-foreground"
          >
            LocalMemo
          </span>
        </button>

        <Tooltip>
          <TooltipTrigger
            render={
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                onClick={onCollapse}
                aria-label="Hide sidebar"
                className="text-sidebar-foreground/65 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
              />
            }
          >
            <PanelLeftCloseIcon />
          </TooltipTrigger>
          <TooltipContent side="right">Hide sidebar</TooltipContent>
        </Tooltip>
      </div>

      {/* Primary actions: New research + Search */}
      <div className="flex flex-col gap-1 px-2.5 pb-2">
        <button
          type="button"
          onClick={onNewResearch}
          className={cn(
            "flex h-8 w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 text-[13px] font-medium transition-colors",
            activeView === "ask" || activeView === "demo"
              ? "bg-sidebar-accent text-sidebar-accent-foreground"
              : "text-sidebar-foreground hover:bg-sidebar-accent/70"
          )}
        >
          <PlusIcon className="size-4 text-sidebar-foreground/70" />
          <span>{scope === "demo" ? "Demo examples" : "New research"}</span>
        </button>

        <div className="relative flex items-center">
          <SearchIcon className="pointer-events-none absolute left-2.5 size-3.5 text-sidebar-foreground/60" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            maxLength={200}
            placeholder="Search memos & citations"
            aria-label="Search research history"
            className="h-8 w-full rounded-lg bg-transparent pr-7 pl-8 text-[13px] text-sidebar-foreground placeholder:text-sidebar-foreground/55 focus:bg-sidebar-accent/50 focus:outline-none"
          />
          {query && (
            <button
              type="button"
              onClick={() => setQuery("")}
              aria-label="Clear search"
              className="absolute right-2 rounded p-0.5 text-sidebar-foreground/65 hover:text-sidebar-foreground"
            >
              <XIcon className="size-3" />
            </button>
          )}
        </div>
      </div>

      {/* Scrollable Matters + Recents */}
      <ScrollArea className="min-h-0 flex-1">
        <div className="flex flex-col gap-4 px-2 py-1">
          {scope === "workspace" && activeJobs.length > 0 && (
            <InProgress
              jobs={activeJobs}
              viewing={{ activeView, jobId: viewingJobId, item: selectedItem }}
              cancellingJobIds={cancellingJobIds}
              resolveDocName={resolveDocName}
              onSelect={onSelectActiveJob}
              onCancel={onCancelJob}
            />
          )}

          {/* Matters & Public Authorities (Claude Projects / Gemini Notebooks style).
              Hidden in demo scope, so there is no way to create or open a client matter. */}
          {scope === "workspace" && (
          <div className="flex flex-col gap-0.5">
            <div className="flex items-center justify-between px-2.5 py-1">
              <span className="text-[11px] font-medium text-sidebar-foreground/60">
                Matters
              </span>
              <Tooltip>
                <TooltipTrigger
                  render={
                    <button
                      type="button"
                      onClick={onOpenNewMatter}
                      aria-label="New client matter"
                      className="cursor-pointer rounded p-0.5 text-sidebar-foreground/65 transition-colors hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
                    />
                  }
                >
                  <FolderPlusIcon className="size-3.5" />
                </TooltipTrigger>
                <TooltipContent side="right">
                  New client matter (mapped once)
                </TooltipContent>
              </Tooltip>
            </div>

            {pinnedFirst(clientMatters.filter((m) => !m.archived)).map((matter) => (
              <MatterRow
                key={matter.id}
                matter={matter}
                active={activeView === "matter" && activeMatterId === matter.id}
                onSelect={onSelectMatter}
                actions={matterActions}
              />
            ))}

            {publicAuthorities.map((auth) => {
              const isActive =
                activeView === "matter" && activeMatterId === auth.id;
              return (
                <button
                  key={auth.id}
                  type="button"
                  onClick={() => onSelectMatter(auth)}
                  className={cn(
                    "group flex h-8 w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 text-left text-[13px] transition-colors",
                    isActive
                      ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground"
                      : "text-sidebar-foreground/85 hover:bg-sidebar-accent/55 hover:text-sidebar-accent-foreground"
                  )}
                >
                  <BookOpenIcon className="size-3.5 shrink-0 text-sidebar-foreground/65" />
                  <span className="min-w-0 flex-1 truncate">{auth.name}</span>
                </button>
              );
            })}

            {archived.length > 0 && (
              <>
                <button
                  type="button"
                  aria-expanded={showArchived}
                  onClick={() => setShowArchived((v) => !v)}
                  className="flex h-7 w-full cursor-pointer items-center gap-1.5 rounded-lg px-2.5 text-left text-[11px] font-medium text-sidebar-foreground/60 hover:text-sidebar-foreground"
                >
                  <ChevronRightIcon className={cn("size-3 transition-transform", showArchived && "rotate-90")} />
                  Archived ({archived.length})
                </button>
                {showArchived &&
                  archived.map((matter) => (
                    <MatterRow
                      key={matter.id}
                      matter={matter}
                      active={activeView === "matter" && activeMatterId === matter.id}
                      onSelect={onSelectMatter}
                      actions={matterActions}
                    />
                  ))}
              </>
            )}
          </div>
          )}

          {/* Recents (single clean chronological history, no eval-set clutter) */}
          <div className="flex flex-col gap-0.5">
            <div className="px-2.5 py-1 text-[11px] font-medium text-sidebar-foreground/60">
              {scope === "demo" ? "Examples" : "Recents"}
            </div>

            {isLoading ? (
              <div className="flex flex-col gap-1.5 px-1">
                {Array.from({ length: 7 }).map((_, i) => (
                  <Skeleton key={i} className="h-7 w-full rounded-md" />
                ))}
              </div>
            ) : error ? (
              <p className="px-2.5 py-3 text-xs text-destructive">
                {error.message}
              </p>
            ) : recentItems.length === 0 ? (
              <p className="px-2.5 py-4 text-xs text-muted-foreground">
                No matching research
              </p>
            ) : (
              recentItems.map(({ item: it, hit }) => (
                <ChatRow
                  key={`${it.run}/${it.model}/${it.id}`}
                  item={it}
                  hit={hit}
                  active={
                    activeView === "replay" &&
                    selectedItem?.run === it.run &&
                    selectedItem?.model === it.model &&
                    selectedItem?.id === it.id
                  }
                  scope={scope}
                  // A deleted matter's name is only known to the server, from the chat's own record.
                  subtitle={`${hit && isMatterDoc(it.doc) ? hit.doc_title : resolveDocName(it.doc)} · ${shortRunDate(it.run)}`}
                  onSelect={onSelectItem}
                  actions={chatActions}
                />
              ))
            )}
          </div>
        </div>
      </ScrollArea>

      {/* Bottom local status + theme footer */}
      <div className="flex shrink-0 items-center justify-between gap-2 border-t border-sidebar-border px-3 py-2.5">
        <Tooltip>
          <TooltipTrigger
            render={
              <div className="flex min-w-0 items-center gap-2 text-xs text-sidebar-foreground/70" />
            }
          >
            <span
              className={cn(
                "inline-block size-2 shrink-0 rounded-full",
                localReady ? "bg-local" : "bg-muted-foreground/40"
              )}
            />
            <span className="flex items-center gap-1 truncate font-mono text-[11px]">
              <LockIcon className="size-3 shrink-0 text-local" />
              {localReady ? "Ready · Local" : "Local · Setup needed"}
            </span>
          </TooltipTrigger>
          <TooltipContent side="top" align="start">
            <div className="flex flex-col gap-0.5 text-xs">
              <span>Local server only — full documents stay on this machine.</span>
              <span>
                Local model{model ? ` ${model}` : ""}: {localReady ? "ready" : "not ready (see Settings)"}
              </span>
            </div>
          </TooltipContent>
        </Tooltip>

        <div className="flex items-center gap-0.5">
          <Tooltip>
            <TooltipTrigger
              render={
                <Button
                  type="button"
                  variant={activeView === "settings" ? "secondary" : "ghost"}
                  size="icon-xs"
                  onClick={onOpenSettings}
                  aria-label="Settings"
                  className="text-sidebar-foreground/65 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
                />
              }
            >
              <SettingsIcon />
            </TooltipTrigger>
            <TooltipContent side="top">
              Settings &amp; Savant spend
            </TooltipContent>
          </Tooltip>

          <Tooltip>
            <TooltipTrigger
              render={
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-xs"
                  onClick={onToggleTheme}
                  aria-label={
                    theme === "dark" ? "Switch to light mode" : "Switch to dark mode"
                  }
                  className="text-sidebar-foreground/65 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
                />
              }
            >
              {theme === "dark" ? <SunIcon /> : <MoonIcon />}
            </TooltipTrigger>
            <TooltipContent side="top">
              {theme === "dark" ? "Light mode" : "Dark mode"}
            </TooltipContent>
          </Tooltip>
        </div>
      </div>
    </aside>
  );
}
