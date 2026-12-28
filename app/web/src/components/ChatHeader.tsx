import {
  BookOpenIcon,
  FolderIcon,
  LinkIcon,
  PanelLeftOpenIcon,
  PanelRightCloseIcon,
  PanelRightOpenIcon,
  ShieldCheckIcon,
} from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { isMatterDoc, itemDocName } from "@/lib/api";
import type { Scope } from "@/lib/hash-route";
import type { Matter } from "@/lib/matters";
import type { ItemDetail } from "@/lib/types";

interface ChatHeaderProps {
  activeView: "ask" | "replay" | "matter" | "settings" | "demo" | "job";
  /** The document the open research job is over, once known. */
  jobDocName?: string | null;
  item?: ItemDetail;
  activeMatter?: Matter | null;
  sidebarOpen: boolean;
  onOpenSidebar: () => void;
  inspectorOpen: boolean;
  onToggleInspector: () => void;
  memoPct: string | null;
  /** Characters that left this computer for this item (0 for your own chats). */
  sentTotal: number;
  onOpenEgress: () => void;
  scope: Scope;
  /** This copy has the demo bundle. */
  demoAvailable: boolean;
  onViewDemo: () => void;
}

export function ChatHeader({
  activeView,
  jobDocName,
  item,
  activeMatter,
  sidebarOpen,
  onOpenSidebar,
  inspectorOpen,
  onToggleInspector,
  memoPct,
  sentTotal,
  onOpenEgress,
  scope,
  demoAvailable,
  onViewDemo,
}: ChatHeaderProps) {
  // A matter chat sent nothing itself, but its map was sent: never say "nothing left" for one.
  const matterChat = item?.egress?.kind === "matter";
  const [pill, pillHint] =
    sentTotal > 0
      ? [
          memoPct ? `Memo sent (${memoPct}%)` : "Memo sent",
          "Inspect what stayed local vs. what was sent",
        ]
      : matterChat
        ? [
            "0 sent by this chat",
            "0 characters sent by this chat. Inspect matter map egress and what stayed local",
          ]
        : ["Local only · 0 sent", "Nothing left this computer. Inspect what stayed local"];

  const handleCopyLink = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href);
      toast.success("Link copied");
    } catch {
      toast.error("Could not copy link");
    }
  };

  return (
    <header data-print-hide className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-border px-3">
      {/* Left: sidebar toggle + clean Matter / Authority title (no Sonnet/Savant slider) */}
      <div className="flex min-w-0 items-center gap-2">
        {!sidebarOpen && (
          <Tooltip>
            <TooltipTrigger
              render={
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  onClick={onOpenSidebar}
                  aria-label="Show sidebar"
                  className="text-muted-foreground hover:text-foreground"
                />
              }
            >
              <PanelLeftOpenIcon />
            </TooltipTrigger>
            <TooltipContent side="bottom">Show sidebar</TooltipContent>
          </Tooltip>
        )}

        {activeView === "ask" ? (
          <span className="px-1 text-sm font-medium text-foreground">
            New research
          </span>
        ) : activeView === "demo" ? (
          <span className="px-1 text-sm font-medium text-foreground">
            Demo examples
          </span>
        ) : activeView === "settings" ? (
          <span className="px-1 text-sm font-medium text-foreground">
            Settings
          </span>
        ) : activeView === "job" ? (
          jobDocName ? (
            <div className="flex min-w-0 items-center gap-2 px-1">
              <span className="truncate text-sm font-medium text-foreground">{jobDocName}</span>
              <span className="shrink-0 text-sm text-muted-foreground">/ Research in progress</span>
            </div>
          ) : (
            <span className="px-1 text-sm font-medium text-foreground">Research in progress</span>
          )
        ) : activeView === "matter" && activeMatter ? (
          <div className="flex min-w-0 items-center gap-2 px-1">
            {activeMatter.kind === "client_matter" ? (
              <FolderIcon className="size-4 shrink-0 text-local" />
            ) : (
              <BookOpenIcon className="size-4 shrink-0 text-muted-foreground" />
            )}
            <span className="shrink-0 text-sm text-muted-foreground">Matters /</span>
            <span className="truncate text-sm font-medium text-foreground">
              {activeMatter.name}
            </span>
            {activeMatter.matterNumber && (
              <span className="hidden font-mono text-xs text-muted-foreground sm:inline">
                #{activeMatter.matterNumber}
              </span>
            )}
          </div>
        ) : item ? (
          <div className="flex min-w-0 items-center gap-2 px-1">
            {isMatterDoc(item.doc) ? (
              <FolderIcon className="size-3.5 shrink-0 text-local" />
            ) : (
              <BookOpenIcon className="size-3.5 shrink-0 text-muted-foreground" />
            )}
            <span className="truncate text-sm font-medium text-foreground">
              {itemDocName(item)}
            </span>
            <span className="shrink-0 text-sm text-muted-foreground">
              / {item.kind === "chat" ? "Research memo" : "Evaluation"}
            </span>
          </div>
        ) : (
          <span className="px-1 text-sm font-medium text-muted-foreground">
            Research
          </span>
        )}
      </div>

      {/* Right: Privacy quick pill + copy link + inspector toggle */}
      <div className="flex shrink-0 items-center gap-1.5">
        {activeView === "ask" && scope === "workspace" && demoAvailable && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onViewDemo}
            className="text-xs text-muted-foreground hover:text-foreground"
          >
            <BookOpenIcon data-icon="inline-start" />
            Demo examples
          </Button>
        )}
        {activeView === "replay" && item && (
          <>
            <Tooltip>
              <TooltipTrigger
                render={
                  <button
                    type="button"
                    onClick={onOpenEgress}
                    className="hidden cursor-pointer items-center gap-1.5 rounded-full border border-local-border bg-local-subtle px-2.5 py-1 text-[11px] font-medium text-local transition-colors hover:brightness-95 md:inline-flex"
                  />
                }
              >
                <ShieldCheckIcon className="size-3.5" />
                <span className="font-mono tabular-nums">
                  {pill}
                </span>
              </TooltipTrigger>
              <TooltipContent side="bottom">{pillHint}</TooltipContent>
            </Tooltip>

            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    onClick={handleCopyLink}
                    aria-label="Copy link"
                    className="text-muted-foreground hover:text-foreground"
                  />
                }
              >
                <LinkIcon />
              </TooltipTrigger>
              <TooltipContent side="bottom">Copy link</TooltipContent>
            </Tooltip>

            <Tooltip>
              <TooltipTrigger
                render={
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    onClick={onToggleInspector}
                    aria-label={
                      inspectorOpen ? "Hide inspector" : "Show inspector"
                    }
                    className="text-muted-foreground hover:text-foreground"
                  />
                }
              >
                {inspectorOpen ? (
                  <PanelRightCloseIcon />
                ) : (
                  <PanelRightOpenIcon />
                )}
              </TooltipTrigger>
              <TooltipContent side="bottom">
                {inspectorOpen ? "Hide inspector" : "Show inspector"}
              </TooltipContent>
            </Tooltip>
          </>
        )}
      </div>
    </header>
  );
}
