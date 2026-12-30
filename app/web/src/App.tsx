import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ActiveJobView } from "@/components/ActiveJobView";
import { AskChatView } from "@/components/AskChatView";
import { DeleteChatDialog, RenameChatDialog } from "@/components/ChatActionDialogs";
import type { ChatActions, ChatRef } from "@/components/ChatRow";
import { ChatHeader } from "@/components/ChatHeader";
import { ChatSidebar } from "@/components/ChatSidebar";
import { ChatThread } from "@/components/ChatThread";
import { DemoAnswerView } from "@/components/DemoAnswerView";
import { DemoLanding } from "@/components/DemoLanding";
import {
  InspectorPanel,
  type InspectorView,
} from "@/components/InspectorPanel";
import { DemoBanner, LaunchScreen } from "@/components/LaunchScreen";
import { MatterDetailView } from "@/components/MatterDetailView";
import { DeleteMatterDialog, RenameMatterDialog } from "@/components/MatterActionDialogs";
import type { MatterActions } from "@/components/MatterRow";
import { MatterDialog } from "@/components/MatterDialog";
import { SettingsView } from "@/components/SettingsView";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import {
  cancelJob,
  deleteChat,
  DOC_SHORT_NAMES,
  fetchActiveJobs,
  fetchDemoAnswers,
  fetchEnv,
  fetchItem,
  fetchJob,
  fetchRuns,
  renameChat,
  RequestError,
} from "@/lib/api";
import {
  chatKey,
  endedJobsNeedingNotice,
  isViewingJob,
  jobChatKey,
  type ActiveJob,
  type BusyJobRef,
  type ViewingTarget,
} from "@/lib/activeJobs";
import {
  buildHash,
  parseHash,
  replaceHash,
  type HashState,
  type Scope,
} from "@/lib/hash-route";
import { pinnedFirst, reportUploads, useMattersStore, type Matter } from "@/lib/matters";
import { matterHandle } from "@/lib/askTarget";
import { inspectorTab } from "@/lib/inspector";
import { dedupeRecentItems, makeDocNameResolver } from "@/lib/recents";
import { useLocalSettings } from "@/lib/settings";
import type { OpenSource, ReaderId, RunItemSummary } from "@/lib/types";

const LAUNCH_SEEN_KEY = "localmemo-launch-seen";

function useThemeState() {
  const [theme, setTheme] = React.useState<"light" | "dark">(() => {
    try {
      const saved = window.localStorage.getItem("savant-theme");
      if (saved === "light" || saved === "dark") return saved;
    } catch {
      // ignore storage errors
    }
    return "dark";
  });

  React.useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    try {
      window.localStorage.setItem("savant-theme", theme);
    } catch {
      // ignore storage errors
    }
  }, [theme]);

  const toggleTheme = React.useCallback(() => {
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
  }, []);

  return { theme, toggleTheme };
}

export function App() {
  const queryClient = useQueryClient();
  const { theme, toggleTheme } = useThemeState();

  const [route, setRoute] = React.useState<HashState>(() =>
    parseHash(window.location.hash)
  );
  const scope: Scope = route.scope;
  const { settings, settingsReady, updateSettings } = useLocalSettings(scope);
  // The launch screen is for a plain launch only: a URL that already names a view goes straight to it.
  const launchEligible = React.useRef(
    window.location.hash.replace(/^#/, "") === ""
  );
  const [launchSeen, setLaunchSeen] = React.useState(() => {
    try {
      return window.sessionStorage.getItem(LAUNCH_SEEN_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [sidebarOpen, setSidebarOpen] = React.useState(true);
  const [inspectorOpen, setInspectorOpen] = React.useState(true);

  const {
    publicAuthorities,
    clientMatters,
    allMatters,
    progress: mapProgress,
    createMatter,
    addFiles,
    removeFile,
    saveFile,
    readFileAgain,
    editReview,
    updateMatter,
    saveIntake,
    answerQuestions,
    deleteMatter,
    remapMatter,
    approveMatter,
    discardReview,
    refresh: refreshMatters,
  } = useMattersStore(scope === "workspace");

  const [viewingMatterId, setViewingMatterId] = React.useState<string | null>(
    () => parseHash(window.location.hash).matter ?? null
  );
  const [composerMatterId, setComposerMatterId] = React.useState<string | null>(
    null
  );
  const [askDraft, setAskDraft] = React.useState("");
  const [followupDrafts, setFollowupDrafts] = React.useState<Record<string, string>>({});
  const [cancellingJobIds, setCancellingJobIds] = React.useState<Set<string>>(() => new Set());
  const handledJobIdsRef = React.useRef<Set<string>>(new Set());
  const prevActiveJobsRef = React.useRef<ActiveJob[]>([]);
  const askDraftRef = React.useRef(askDraft);
  askDraftRef.current = askDraft;
  const allMattersRef = React.useRef<Matter[]>(allMatters);
  allMattersRef.current = allMatters;
  const [matterDialogOpen, setMatterDialogOpen] = React.useState(false);
  const [dialogPrefillFiles, setDialogPrefillFiles] = React.useState<File[]>(
    []
  );

  // Query keys carry the scope, so workspace data is never shown in demo, nor the reverse.
  const workspaceRuns = useQuery({
    queryKey: ["runs", scope],
    queryFn: () => fetchRuns(scope),
    enabled: scope === "workspace",
  });
  // Demo: one entry per question, from demo/answers.json. No runs, memos or sources are read.
  const answersQuery = useQuery({
    queryKey: ["demo-answers"],
    queryFn: fetchDemoAnswers,
    enabled: scope === "demo",
  });
  const demoRuns = React.useMemo(
    () => [
      {
        run: "demo",
        items: (answersQuery.data?.questions ?? []).map((q) => ({
          run: "demo",
          model: "answers",
          id: q.id,
          doc: q.doc,
          question: q.question,
          set: q.id.startsWith("F-") ? "fresh" : "original",
          readers: Object.keys(q.readers),
          title: q.title,
          summary: Object.values(q.readers)
            .map((r) => `${r.label}: ${r.grade ?? "-"}`)
            .join(" · "),
          grades: Object.values(q.readers).map((r) => ({ label: r.label, grade: r.grade })),
        })),
      },
    ],
    [answersQuery.data]
  );
  const runsQuery =
    scope === "demo"
      ? {
          data: demoRuns,
          isLoading: answersQuery.isLoading,
          error: answersQuery.error,
        }
      : workspaceRuns;

  const envQuery = useQuery({
    queryKey: ["env"],
    queryFn: fetchEnv,
    refetchOnWindowFocus: "always", // restart_needed changes while the page is open
  });

  const activeJobsQuery = useQuery({
    queryKey: ["active-jobs"],
    queryFn: fetchActiveJobs,
    enabled: scope === "workspace",
    staleTime: 0,
    refetchOnWindowFocus: "always",
    refetchInterval: (q) => (q.state.data?.jobs.length ? 3000 : false),
  });
  const activeJobs = React.useMemo(
    () => (scope === "workspace" ? (activeJobsQuery.data?.jobs ?? []) : []),
    [scope, activeJobsQuery.data]
  );
  const activeJobsRef = React.useRef<ActiveJob[]>(activeJobs);
  activeJobsRef.current = activeJobs;

  const itemQuery = useQuery({
    queryKey: [
      "item",
      scope,
      route.item?.run,
      route.item?.model,
      route.item?.id,
    ],
    queryFn: () =>
      fetchItem(route.item!.run, route.item!.model, route.item!.id, scope),
    enabled:
      scope === "workspace" && route.mode === "replay" && Boolean(route.item),
  });

  // Switching scope, by any route, leaves no matter view, composer or dialog behind.
  const prevScopeRef = React.useRef<Scope>(scope);
  React.useEffect(() => {
    if (prevScopeRef.current === scope) return;
    prevScopeRef.current = scope;
    setViewingMatterId(null);
    setComposerMatterId(null);
    setMatterDialogOpen(false);
    setDialogPrefillFiles([]);
  }, [scope]);

  // A link into the demo, in a copy without the demo bundle, falls back to the workspace.
  const envSettled = envQuery.isSuccess || envQuery.isError;
  const demoAvailable = envQuery.data?.demo_available === true;
  React.useEffect(() => {
    if (scope !== "demo" || !envSettled || demoAvailable) return;
    toast("Demo data is not available in this copy.");
    setRoute((prev) => {
      const next: HashState = {
        scope: "workspace",
        mode: prev.mode === "settings" ? "settings" : "replay",
        item: null,
        tab: null,
        src: null,
      };
      replaceHash(next);
      return next;
    });
  }, [scope, envSettled, demoAvailable]);

  React.useEffect(() => {
    const onHashChange = () => {
      const next = parseHash(window.location.hash);
      setViewingMatterId(next.matter ?? null);
      setRoute(next);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const readers = React.useMemo(
    () => (itemQuery.data ? Object.keys(itemQuery.data.readers) : []),
    [itemQuery.data]
  );

  const activeReader: ReaderId | null = React.useMemo(() => {
    if (route.tab?.startsWith("reader:")) {
      const r = route.tab.slice("reader:".length);
      if (readers.includes(r)) return r;
    }
    if (readers.includes("sonnet")) return "sonnet";
    return readers[0] ?? null;
  }, [route.tab, readers]);

  const inspectorView: InspectorView = React.useMemo(() => {
    if (route.tab === "memo") return "memo";
    if (route.tab === "sent") return "egress";
    return "overview";
  }, [route.tab]);

  React.useEffect(() => {
    if (route.src || route.tab === "memo" || route.tab === "sent") {
      setInspectorOpen(true);
    }
  }, [route.src, route.tab]);

  const updateRoute = React.useCallback(
    (updater: (prev: HashState) => HashState) => {
      setRoute((prev) => {
        const next = updater(prev);
        replaceHash(next);
        return next;
      });
    },
    []
  );

  // "New research" in the workspace; in demo it opens the demo examples instead.
  const handleNewResearch = React.useCallback(() => {
    setViewingMatterId(null);
    setComposerMatterId(null);
    updateRoute((prev) => ({
      scope: prev.scope,
      mode: prev.scope === "demo" ? "replay" : "ask",
      item: null,
      tab: null,
      src: null,
    }));
  }, [updateRoute]);

  const handleOpenSettings = React.useCallback(() => {
    setViewingMatterId(null);
    updateRoute((prev) => ({
      scope: prev.scope,
      mode: "settings",
      item: null,
      tab: null,
      src: null,
    }));
  }, [updateRoute]);

  const switchScope = React.useCallback(
    (next: Scope) => {
      setViewingMatterId(null);
      setComposerMatterId(null);
      setMatterDialogOpen(false);
      updateRoute(() => ({
        scope: next,
        mode: "replay",
        item: null,
        tab: null,
        src: null,
      }));
    },
    [updateRoute]
  );

  const dismissLaunch = React.useCallback(() => {
    setLaunchSeen(true);
    try {
      window.sessionStorage.setItem(LAUNCH_SEEN_KEY, "1");
    } catch {
      // ignore storage errors
    }
  }, []);

  const handleSelectItem = React.useCallback(
    (item: RunItemSummary) => {
      setViewingMatterId(null);
      // A chat shows its memo in the thread; a recorded evaluation opens on its reader.
      const defaultTab = item.readers.length ? `reader:${item.readers[0]}` : null;
      updateRoute((prev) => ({
        scope: prev.scope,
        mode: "replay",
        item: { run: item.run, model: item.model, id: item.id },
        tab: defaultTab,
        src: null,
      }));
    },
    [updateRoute]
  );

  const openMatterRoute = React.useCallback(
    (id: string) => {
      setViewingMatterId(id);
      updateRoute(() => ({
        scope: "workspace",
        mode: "replay",
        item: null,
        tab: null,
        src: null,
        matter: id,
      }));
    },
    [updateRoute]
  );

  // The Override Explorer opens as a new step in the browser's history, so Back returns to the memo.
  const handleOverrides = React.useCallback((id: string, open: boolean) => {
    window.location.hash = buildHash({
      scope: "workspace",
      mode: "replay",
      item: null,
      tab: null,
      src: null,
      matter: id,
      overrides: open,
    });
  }, []);

  const handleSelectMatter = React.useCallback(
    (matter: Matter) => {
      openMatterRoute(matter.id);
    },
    [openMatterRoute]
  );

  const handleOpenMatterById = React.useCallback(
    (id: string) => {
      openMatterRoute(id);
    },
    [openMatterRoute]
  );

  const openChatItem = React.useCallback(
    (run: string, model: string, id: string) => {
      setViewingMatterId(null);
      updateRoute(() => ({
        scope: "workspace",
        mode: "replay",
        item: { run, model, id },
        tab: null,
        src: null,
      }));
    },
    [updateRoute]
  );

  const openJobRoute = React.useCallback(
    (jobId: string) => {
      setViewingMatterId(null);
      updateRoute(() => ({
        scope: "workspace",
        mode: "replay",
        item: null,
        tab: null,
        src: null,
        job: jobId,
      }));
    },
    [updateRoute]
  );

  const handleSelectActiveJob = React.useCallback(
    (job: BusyJobRef) => {
      setViewingMatterId(null);
      if (jobChatKey(job) !== null) {
        const { run, model, id } = job.meta!;
        openChatItem(run!, model!, id!);
      } else {
        openJobRoute(job.id);
      }
    },
    [openChatItem, openJobRoute]
  );

  const invalidateActiveJobs = React.useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["active-jobs"] });
  }, [queryClient]);

  const markJobHandled = React.useCallback((jobId: string) => {
    handledJobIdsRef.current.add(jobId);
  }, []);

  const isJobHandled = React.useCallback((jobId: string) => {
    return handledJobIdsRef.current.has(jobId);
  }, []);

  const setJobCancelling = React.useCallback((jobId: string, on: boolean) => {
    setCancellingJobIds((prev) => {
      const has = prev.has(jobId);
      if (has === on) return prev;
      const next = new Set(prev);
      if (on) next.add(jobId);
      else next.delete(jobId);
      return next;
    });
  }, []);

  const setFollowupDraftForChat = React.useCallback(
    (key: string, update: (current: string) => string) => {
      setFollowupDrafts((prev) => {
        const current = prev[key] ?? "";
        const next = update(current);
        if (next === current) return prev;
        if (!next) {
          const copy = { ...prev };
          delete copy[key];
          return copy;
        }
        return { ...prev, [key]: next };
      });
    },
    []
  );

  const handleEditAndAskAgain = React.useCallback(
    (doc: string | undefined, question: string) => {
      const matterId = doc
        ? (allMattersRef.current.find((m) => matterHandle(m) === doc)?.id ?? null)
        : null;
      setViewingMatterId(null);
      updateRoute(() => ({
        scope: "workspace",
        mode: "ask",
        item: null,
        tab: null,
        src: null,
      }));
      const current = askDraftRef.current.trim();
      if (!current || current === question.trim()) {
        setAskDraft(question);
        setComposerMatterId(matterId);
      } else {
        toast("You already have a draft question", {
          action: {
            label: "Replace draft",
            onClick: () => {
              setAskDraft(question);
              setComposerMatterId(matterId);
            },
          },
        });
      }
    },
    [updateRoute]
  );

  const handleJobStarted = React.useCallback(
    (jobId: string, opts: { navigate: boolean }) => {
      invalidateActiveJobs();
      if (opts.navigate) {
        openJobRoute(jobId);
      }
    },
    [invalidateActiveJobs, openJobRoute]
  );

  const handleStartResearchInMatter = React.useCallback(
    (matter: Matter) => {
      setComposerMatterId(matter.id);
      setViewingMatterId(null);
      updateRoute(() => ({
        scope: "workspace",
        mode: "ask",
        item: null,
        tab: null,
        src: null,
      }));
    },
    [updateRoute]
  );

  const handleOpenNewMatter = React.useCallback((prefillFiles?: File[]) => {
    setDialogPrefillFiles(prefillFiles ?? []);
    setMatterDialogOpen(true);
  }, []);

  const handleCreateMatter = React.useCallback(
    async (
      input: { name: string; matterNumber?: string; files: File[] },
      onUploaded?: (done: number) => void
    ) => {
      const created = await createMatter({
        name: input.name,
        matterNumber: input.matterNumber,
      });
      // A new matter is not mapped yet, so it is not offered in the composer.
      openMatterRoute(created.id);
      if (input.files.length > 0) {
        reportUploads(await addFiles(created.id, input.files, onUploaded));
      }
      return created;
    },
    [createMatter, addFiles, openMatterRoute]
  );

  const handleDeleteMatter = React.useCallback(
    async (matterId: string) => {
      await deleteMatter(matterId);
      setViewingMatterId((cur) => {
        if (cur === matterId) {
          updateRoute(() => ({
            scope: "workspace",
            mode: "ask",
            item: null,
            tab: null,
            src: null,
          }));
          return null;
        }
        return cur;
      });
      setComposerMatterId((cur) => (cur === matterId ? null : cur));
    },
    [deleteMatter, updateRoute]
  );

  const handleInspectorViewChange = React.useCallback(
    (nextView: InspectorView) => {
      setInspectorOpen(true);
      updateRoute((prev) => ({
        ...prev,
        tab: inspectorTab(nextView, activeReader),
      }));
    },
    [activeReader, updateRoute]
  );

  // The last citation clicked: `n` goes up on every click, so the same one scrolls again.
  const [sourceClick, setSourceClick] = React.useState<{ n: number; at: string | null; mapHash?: string }>({ n: 0, at: null });
  // Read when a citation is clicked: a handler that changed with the address would redraw the whole memo.
  const routeNow = React.useRef(route);
  React.useLayoutEffect(() => {
    routeNow.current = route;
  }, [route]);
  const sourceOpener = React.useRef<Element | null>(null);

  const handleOpenSource = React.useCallback<OpenSource>(
    (key, lines, mapHash, cols) => {
      sourceOpener.current = document.activeElement;
      setInspectorOpen(true);
      const { lines: _lines, cols: _cols, ...rest } = routeNow.current;
      const next: HashState = { ...rest, src: key, ...(lines ? { lines } : {}), ...(lines && cols ? { cols } : {}) };
      // Kept with its whole address: another chat may open the same section from another map.
      setSourceClick((prev) => ({ n: prev.n + 1, at: buildHash(next), mapHash }));
      updateRoute(() => next);
    },
    [updateRoute]
  );

  const handleCloseSource = React.useCallback(() => {
    updateRoute(({ lines: _lines, cols: _cols, ...prev }) => ({ ...prev, src: null }));
    const opener = sourceOpener.current;
    sourceOpener.current = null;
    requestAnimationFrame(() => {
      if (!opener) return;
      // A link in the inspector's own memo view was replaced by the source: find it again.
      const href = opener.getAttribute("href");
      const link = opener.isConnected ? opener
        : [...document.querySelectorAll("aside a")].find((a) => href && a.getAttribute("href") === href);
      (link as HTMLElement | undefined)?.focus({ preventScroll: opener.isConnected });
    });
  }, [updateRoute]);

  React.useEffect(() => {
    if (!route.src) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") handleCloseSource();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [route.src, handleCloseSource]);

  const handleJobDone = React.useCallback(
    async (run: string, model: string, id: string) => {
      await queryClient.invalidateQueries({ queryKey: ["runs"] });
      setViewingMatterId(null);
      updateRoute(() => ({
        scope: "workspace",
        mode: "replay",
        item: { run, model, id },
        tab: null,
        src: null,
      }));
    },
    [queryClient, updateRoute]
  );

  const allItems = React.useMemo(
    () => (runsQuery.data ?? []).flatMap((r) => r.items),
    [runsQuery.data]
  );

  const [renaming, setRenaming] = React.useState<Matter | null>(null);
  const [deleting, setDeleting] = React.useState<Matter | null>(null);
  const matterActions: MatterActions = {
    onResearch: handleStartResearchInMatter,
    onRename: setRenaming,
    onDelete: setDeleting,
    onOverrides: (m) => handleOverrides(m.id, true),
    onPin: (m, pinned) => {
      updateMatter(m.id, { pinned }).catch((e: Error) => toast.error(e.message));
    },
    onArchive: (m, archived) => {
      updateMatter(m.id, { archived }).then(
        () => {
          if (archived) setComposerMatterId((cur) => (cur === m.id ? null : cur));
          toast.success(archived ? `Archived "${m.name}". Nothing was deleted.` : `Restored "${m.name}".`);
        },
        (e: Error) => toast.error(e.message)
      );
    },
  };

  const [renamingChat, setRenamingChat] = React.useState<ChatRef | null>(null);
  const [deletingChat, setDeletingChat] = React.useState<ChatRef | null>(null);
  const chatActions: ChatActions = { onRename: setRenamingChat, onDelete: setDeletingChat };

  const handleRenameChat = async (chat: ChatRef, title: string) => {
    const saved = await renameChat(chat.run, chat.model, chat.id, title);
    void queryClient.invalidateQueries({ queryKey: ["runs"] });
    void queryClient.invalidateQueries({ queryKey: ["item", "workspace", chat.run, chat.model, chat.id] });
    void queryClient.invalidateQueries({ queryKey: ["search"] });
    toast.success(saved.title ? `Renamed to "${saved.title}".` : "The chat uses its question as the title again.");
  };

  const handleDeleteChat = async (chat: ChatRef) => {
    let warning: string | null = null;
    try {
      await deleteChat(chat.run, chat.model, chat.id);
    } catch (err) {
      // Off the list, with some files left for the next start: the chat is gone all the same.
      if (!(err instanceof RequestError && err.removedFromList)) throw err;
      warning = err.message;
    }
    const open = routeNow.current.item;
    if (open && open.run === chat.run && open.model === chat.model && open.id === chat.id) {
      updateRoute(() => ({ scope: "workspace", mode: "ask", item: null, tab: null, src: null }));
    }
    void queryClient.invalidateQueries({ queryKey: ["runs"] });
    void queryClient.invalidateQueries({ queryKey: ["search"] });
    queryClient.removeQueries({ queryKey: ["item", "workspace", chat.run, chat.model, chat.id] });
    if (warning) toast.warning(warning);
    else toast.success("Deleted the chat from this machine.");
  };

  const sampleItems = React.useMemo(() => dedupeRecentItems(allItems, 3), [allItems]);
  const resolveDocName = React.useMemo(() => makeDocNameResolver(allMatters, DOC_SHORT_NAMES), [allMatters]);

  const viewingMatter = React.useMemo(
    () => allMatters.find((m) => m.id === viewingMatterId) ?? null,
    [allMatters, viewingMatterId]
  );

  const relatedMatterItems = React.useMemo(() => {
    if (!viewingMatter) return [];
    const handle = matterHandle(viewingMatter);
    return allItems.filter((it) => it.doc === handle);
  }, [viewingMatter, allItems]);

  const item = itemQuery.data;
  // The server counts what left the computer; a chat sends nothing.
  const sentTotal = item
    ? item.sent_total ??
      Object.values(item.readers).reduce(
        (sum, r) =>
          sum +
          r.rounds.reduce((acc, round) => acc + (round.prompt_chars || 0), 0),
        0
      )
    : 0;
  const memoPct =
    item?.doc_chars && item.doc_chars > 0
      ? ((item.memo.length / item.doc_chars) * 100).toFixed(2)
      : null;

  // The matter or public law a chat was asked over, when its overrides can be listed.
  const overridesMatter =
    item?.kind === "chat" ? allMatters.find((m) => m.hasMap && matterHandle(m) === item.doc) : undefined;

  const activeView: "ask" | "replay" | "matter" | "settings" | "demo" | "job" =
    viewingMatter
      ? "matter"
      : route.mode === "settings"
        ? "settings"
        : scope === "workspace" && Boolean(route.job)
          ? "job"
          : route.mode === "replay" && Boolean(route.item)
            ? "replay"
            : scope === "demo"
              ? "demo"
              : "ask";

  const viewingRef = React.useRef<ViewingTarget>({
    activeView,
    jobId: route.job ?? null,
    item: route.item,
  });
  viewingRef.current = {
    activeView,
    jobId: route.job ?? null,
    item: route.item,
  };

  const settleEndedJob = React.useCallback(
    async (job: ActiveJob) => {
      if (isViewingJob(job, viewingRef.current)) return;
      if (isJobHandled(job.id)) return;
      markJobHandled(job.id);
      setJobCancelling(job.id, false);

      try {
        const snapshot = await fetchJob(job.id);
        const meta = { ...job.meta, ...snapshot.meta };
        if (job.kind === "ask") {
          if (snapshot.status === "done" && snapshot.result) {
            const { run, model, id } = snapshot.result;
            void queryClient.invalidateQueries({ queryKey: ["runs"] });
            toast.success("Research memo ready", {
              action: {
                label: "Open memo",
                onClick: () => openChatItem(run, model, id),
              },
            });
          } else if (snapshot.status === "error") {
            const q = meta.question ?? "";
            const preview = q.length > 80 ? `${q.slice(0, 80)}…` : q;
            toast.error(snapshot.error || (preview ? `Research failed: ${preview}` : "Research failed"), {
              action: q
                ? {
                    label: "Edit & ask again",
                    onClick: () => handleEditAndAskAgain(meta.doc, q),
                  }
                : undefined,
            });
          } else if (snapshot.status === "cancelled") {
            const q = meta.question ?? "";
            toast("Research cancelled", {
              action: q
                ? {
                    label: "Edit & ask again",
                    onClick: () => handleEditAndAskAgain(meta.doc, q),
                  }
                : undefined,
            });
          }
        } else {
          const { run, model, id, message } = meta;
          const ownerKey = run && model && id ? chatKey(run, model, id) : null;
          if (run && model && id) {
            void queryClient.invalidateQueries({ queryKey: ["item", "workspace", run, model, id] });
          }
          const openAction =
            run && model && id
              ? { label: "Open chat", onClick: () => openChatItem(run, model, id) }
              : undefined;
          if (snapshot.status === "done") {
            toast.success("Follow-up ready", { action: openAction });
          } else if (snapshot.status === "error" || snapshot.status === "cancelled") {
            if (ownerKey && message) {
              setFollowupDraftForChat(ownerKey, (cur) => (cur.trim() ? cur : message));
            }
            if (snapshot.status === "error") {
              toast.error(snapshot.error || "Follow-up failed", { action: openAction });
            } else {
              toast("Follow-up cancelled", { action: openAction });
            }
          }
        }
      } catch (err) {
        if (err instanceof RequestError && err.status === 404) {
          if (job.kind === "followup") {
            const { run, model, id, message } = job.meta;
            if (run && model && id) {
              if (message) {
                setFollowupDraftForChat(chatKey(run, model, id), (cur) => (cur.trim() ? cur : message));
              }
              void queryClient.invalidateQueries({ queryKey: ["item", "workspace", run, model, id] });
            }
            toast.error("Research interrupted — the server may have restarted");
          } else {
            const q = job.meta.question ?? "";
            toast.error("Research interrupted — the server may have restarted", {
              action: q
                ? {
                    label: "Edit & ask again",
                    onClick: () => handleEditAndAskAgain(job.meta.doc, q),
                  }
                : undefined,
            });
          }
        }
      }
    },
    [
      handleEditAndAskAgain,
      isJobHandled,
      markJobHandled,
      openChatItem,
      queryClient,
      setFollowupDraftForChat,
      setJobCancelling,
    ]
  );

  const handleCancelJob = React.useCallback(
    async (jobId: string) => {
      setJobCancelling(jobId, true);
      const findKnown = () =>
        activeJobsRef.current.find((j) => j.id === jobId) ??
        prevActiveJobsRef.current.find((j) => j.id === jobId);
      try {
        const res = await cancelJob(jobId);
        if (res.status === "cancelling") {
          invalidateActiveJobs();
          return;
        }
        setJobCancelling(jobId, false);
        invalidateActiveJobs();
        const known = findKnown();
        if (known) void settleEndedJob(known);
      } catch (err) {
        setJobCancelling(jobId, false);
        if (err instanceof RequestError && err.status === 404) {
          invalidateActiveJobs();
          const known = findKnown();
          if (known) void settleEndedJob(known);
          return;
        }
        toast.error(err instanceof Error ? err.message : "Could not cancel research");
      }
    },
    [invalidateActiveJobs, setJobCancelling, settleEndedJob]
  );

  React.useEffect(() => {
    if (scope !== "workspace") {
      prevActiveJobsRef.current = [];
      return;
    }
    if (!activeJobsQuery.data) return;
    const current = activeJobsQuery.data.jobs;
    const ended = endedJobsNeedingNotice(
      prevActiveJobsRef.current,
      current,
      handledJobIdsRef.current,
      viewingRef.current
    );
    prevActiveJobsRef.current = current;
    const runningIds = new Set(current.map((j) => j.id));
    setCancellingJobIds((prev) => {
      let changed = false;
      for (const id of prev) {
        if (!runningIds.has(id)) changed = true;
      }
      if (!changed) return prev;
      return new Set([...prev].filter((id) => runningIds.has(id)));
    });
    for (const job of ended) {
      void settleEndedJob(job);
    }
  }, [scope, activeJobsQuery.data, settleEndedJob]);

  const viewingJob = activeView === "job" && route.job
    ? activeJobs.find((j) => j.id === route.job) ?? null
    : null;
  const jobDocName = viewingJob
    ? viewingJob.meta.doc_title || resolveDocName(viewingJob.meta.doc)
    : null;

  const currentChatKey = item ? chatKey(item.run, item.model, item.id) : null;
  const followUpCallbacks = React.useMemo(
    () => ({
      onRefresh: () => {
        void itemQuery.refetch();
        void queryClient.invalidateQueries({ queryKey: ["search"] });
      },
      onActiveJobsChange: invalidateActiveJobs,
      onFollowUpStarted: (chat: { run: string; model: string; id: string }) => {
        invalidateActiveJobs();
        void queryClient.invalidateQueries({ queryKey: ["item", "workspace", chat.run, chat.model, chat.id] });
      },
      markJobHandled,
      isJobHandled,
      onSetDraftForChat: setFollowupDraftForChat,
      onOpenRunningJob: handleSelectActiveJob,
    }),
    [
      handleSelectActiveJob,
      invalidateActiveJobs,
      isJobHandled,
      itemQuery,
      markJobHandled,
      queryClient,
      setFollowupDraftForChat,
    ]
  );

  // Hold the first paint until /api/env settles, so a launch screen never flashes over the workspace.
  const launchPending =
    !launchSeen && launchEligible.current && envQuery.isLoading;
  if (launchPending) {
    return <div className="h-screen w-screen bg-background" />;
  }
  const showLaunch =
    !launchSeen &&
    launchEligible.current &&
    envQuery.isSuccess &&
    demoAvailable &&
    scope === "workspace";

  return (
    <TooltipProvider delay={200}>
      <div data-print-root className="flex h-screen w-screen overflow-hidden bg-background text-foreground">
        {showLaunch && (
          <LaunchScreen
            onWorkspace={dismissLaunch}
            onSetup={() => {
              dismissLaunch();
              handleOpenSettings();
            }}
            onDemo={() => {
              dismissLaunch();
              switchScope("demo");
            }}
          />
        )}

        {/* Left Sidebar */}
        {sidebarOpen && (
          <ChatSidebar
            runs={runsQuery.data ?? []}
            isLoading={runsQuery.isLoading}
            error={runsQuery.error instanceof Error ? runsQuery.error : null}
            activeView={activeView}
            activeJobs={activeJobs}
            viewingJobId={route.job ?? null}
            cancellingJobIds={cancellingJobIds}
            onSelectActiveJob={handleSelectActiveJob}
            onCancelJob={handleCancelJob}
            scope={scope}
            selectedItem={route.item}
            activeMatterId={viewingMatterId}
            clientMatters={clientMatters}
            publicAuthorities={publicAuthorities}
            env={envQuery.data}
            localModel={settings.localModel}
            theme={theme}
            onToggleTheme={toggleTheme}
            onOpenSettings={handleOpenSettings}
            onNewResearch={handleNewResearch}
            onOpenNewMatter={() => handleOpenNewMatter()}
            onSelectMatter={handleSelectMatter}
            matterActions={matterActions}
            chatActions={chatActions}
            onSelectItem={handleSelectItem}
            resolveDocName={resolveDocName}
            onCollapse={() => setSidebarOpen(false)}
          />
        )}

        {/* Center Workspace */}
        <div data-print-root className="flex min-w-0 flex-1 flex-col overflow-hidden">
          {scope === "demo" && (
            <div data-print-hide className="shrink-0">
              <DemoBanner onExit={() => switchScope("workspace")} />
            </div>
          )}
          {envQuery.isSuccess && envQuery.data.restart_needed !== false && (
            <div
              data-print-hide
              role="status"
              className="flex min-h-8 shrink-0 items-center border-b border-egress-border bg-egress-subtle px-4 py-1 text-xs text-egress"
            >
              LocalMemo was updated after it started. Restart it to use the new version.
            </div>
          )}
          <ChatHeader
            activeView={activeView}
            jobDocName={jobDocName}
            item={item}
            activeMatter={viewingMatter}
            sidebarOpen={sidebarOpen}
            onOpenSidebar={() => setSidebarOpen(true)}
            inspectorOpen={inspectorOpen}
            onToggleInspector={() => setInspectorOpen((v) => !v)}
            memoPct={memoPct}
            sentTotal={sentTotal}
            onOpenEgress={() => handleInspectorViewChange("egress")}
            scope={scope}
            demoAvailable={demoAvailable}
            onViewDemo={() => switchScope("demo")}
          />

          {activeView === "settings" ? (
            <SettingsView
              env={envQuery.data}
              settings={settings}
              settingsReady={settingsReady}
              onUpdateSettings={updateSettings}
              scope={scope}
              onViewDemo={() => switchScope("demo")}
              onExitDemo={() => switchScope("workspace")}
            />
          ) : activeView === "demo" ? (
            <DemoLanding
              items={allItems}
              isLoading={runsQuery.isLoading}
              error={runsQuery.error instanceof Error ? runsQuery.error : null}
              onSelectItem={handleSelectItem}
            />
          ) : activeView === "matter" && viewingMatter ? (
            <MatterDetailView
              key={viewingMatter.id}
              matter={viewingMatter}
              explorer={Boolean(route.overrides)}
              onExplorer={(open) => handleOverrides(viewingMatter.id, open)}
              onSaveIntake={saveIntake}
              onAnswerQuestions={answerQuestions}
              relatedItems={relatedMatterItems}
              progress={mapProgress[viewingMatter.id]}
              onAddFiles={addFiles}
              onRemoveFile={removeFile}
              onUpdateMatter={updateMatter}
              onUpdateFile={saveFile}
              onReadFileAgain={readFileAgain}
              onEditReview={editReview}
              onDeleteMatter={handleDeleteMatter}
              onRemap={remapMatter}
              onApprove={approveMatter}
              onDiscardReview={discardReview}
              onStartResearchInMatter={handleStartResearchInMatter}
              onSelectItem={handleSelectItem}
            />
          ) : activeView === "job" && route.job ? (
            <ActiveJobView
              jobId={route.job}
              cancellingJobIds={cancellingJobIds}
              onCancelJob={handleCancelJob}
              onJobDone={handleJobDone}
              onActiveJobsChange={invalidateActiveJobs}
              markJobHandled={markJobHandled}
              onEditAndAskAgain={handleEditAndAskAgain}
              onNewResearch={handleNewResearch}
              resolveDocName={resolveDocName}
            />
          ) : activeView === "replay" && scope === "demo" ? (
            <DemoAnswerView
              question={answersQuery.data?.questions.find(
                (q) => q.id === route.item?.id
              )}
              isLoading={answersQuery.isLoading}
              onBack={handleNewResearch}
            />
          ) : activeView === "replay" ? (
            <ChatThread
              item={item}
              isLoading={itemQuery.isLoading}
              error={itemQuery.error instanceof Error ? itemQuery.error : null}
              activeReader={activeReader}
              memoPct={memoPct}
              sentTotal={sentTotal}
              onOpenSource={handleOpenSource}
              onOpenMemo={() => handleInspectorViewChange("memo")}
              onOpenEgress={() => handleInspectorViewChange("egress")}
              onNewResearch={handleNewResearch}
              newResearchLabel={scope === "demo" ? "Demo examples" : "New research"}
              onOpenOverrides={overridesMatter ? () => handleOverrides(overridesMatter.id, true) : undefined}
              canFollowUp={scope === "workspace" && item?.kind === "chat"}
              draft={currentChatKey ? (followupDrafts[currentChatKey] ?? "") : ""}
              onDraftChange={(text) => {
                if (currentChatKey) setFollowupDraftForChat(currentChatKey, () => text);
              }}
              followUpCallbacks={followUpCallbacks}
              cancellingJobIds={cancellingJobIds}
              onCancelJob={handleCancelJob}
              scope={scope}
              chatActions={chatActions}
            />
          ) : (
            <AskChatView
              env={envQuery.data}
              localModel={settings.localModel}
              question={askDraft}
              onQuestionChange={setAskDraft}
              clientMatters={pinnedFirst(clientMatters.filter((m) => !m.archived))}
              publicAuthorities={publicAuthorities}
              selectedMatterId={composerMatterId}
              onSelectMatterId={setComposerMatterId}
              onOpenNewMatter={handleOpenNewMatter}
              sampleItems={sampleItems}
              resolveDocName={resolveDocName}
              onSelectSample={handleSelectItem}
              onJobStarted={handleJobStarted}
              onOpenRunningJob={handleSelectActiveJob}
              onOpenSetup={handleOpenSettings}
              onOpenMatter={handleOpenMatterById}
              onAskRefused={() => {
                void refreshMatters();
                invalidateActiveJobs();
              }}
            />
          )}
        </div>

        {/* Right Inspector Panel */}
        {activeView === "replay" && inspectorOpen && item && (
          <InspectorPanel
            item={item}
            view={inspectorView}
            onViewChange={handleInspectorViewChange}
            sourceKey={route.src}
            sourceLines={route.lines}
            sourceCols={route.cols}
            sourceMapHash={sourceClick.at === buildHash(route) ? sourceClick.mapHash : item.map_hash}
            sourceClick={sourceClick.n}
            onOpenSource={handleOpenSource}
            onCloseSource={handleCloseSource}
            sentTotal={sentTotal}
            memoPct={memoPct}
            scope={scope}
          />
        )}

        <RenameMatterDialog
          matter={renaming}
          onClose={() => setRenaming(null)}
          onRename={(id, name) => updateMatter(id, { name })}
        />
        <DeleteMatterDialog matter={deleting} onClose={() => setDeleting(null)} onDelete={handleDeleteMatter} />

        <RenameChatDialog chat={renamingChat} onClose={() => setRenamingChat(null)} onRename={handleRenameChat} />
        <DeleteChatDialog chat={deletingChat} onClose={() => setDeletingChat(null)} onDelete={handleDeleteChat} />

        {scope === "workspace" && (
          <MatterDialog
            open={matterDialogOpen}
            onOpenChange={setMatterDialogOpen}
            initialFiles={dialogPrefillFiles}
            onCreate={handleCreateMatter}
          />
        )}

        <Toaster theme={theme} position="bottom-right" />
      </div>
    </TooltipProvider>
  );
}

export default App;
