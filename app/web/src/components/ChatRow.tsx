import * as React from "react";
import { DownloadIcon, FileTextIcon, MoreHorizontalIcon, PencilIcon, Trash2Icon } from "lucide-react";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuGroup,
  ContextMenuItem,
  ContextMenuSeparator,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import type { Scope } from "@/lib/hash-route";
import { displayChatTitle, exportUrl, isUserChat } from "@/lib/memoLibrary";
import type { RunItemSummary, SearchHit } from "@/lib/types";
import { cn } from "@/lib/utils";

/** What can be done to a chat from the sidebar and from its thread. */
export interface ChatActions {
  onRename: (chat: ChatRef) => void;
  onDelete: (chat: ChatRef) => void;
}

/** The chat an action is for. */
export interface ChatRef {
  run: string;
  model: string;
  id: string;
  title?: string;
  question: string;
}

/** A saved memo in the sidebar. In the workspace, right-click, the menu key or the "…" button opens its menu. */
export function ChatRow({
  item,
  active,
  scope,
  subtitle,
  hit,
  onSelect,
  actions,
}: {
  item: RunItemSummary;
  active: boolean;
  scope: Scope;
  /** The document's name and the date. */
  subtitle: string;
  /** The search match to show under the title, when it is in the memo itself. */
  hit?: Pick<SearchHit, "match_in" | "snippet">;
  onSelect: (item: RunItemSummary) => void;
  actions: ChatActions;
}) {
  const title = displayChatTitle(item);
  const look = active
    ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground"
    : "text-sidebar-foreground/85 hover:bg-sidebar-accent/55 hover:text-sidebar-accent-foreground";

  if (scope === "demo") {
    return (
      <button
        type="button"
        onClick={() => onSelect(item)}
        aria-current={active ? "true" : undefined}
        title={item.question}
        className={cn(
          "flex h-8 w-full cursor-pointer items-center rounded-lg px-2.5 text-left text-[13px] transition-colors",
          look
        )}
      >
        <span className="min-w-0 flex-1 truncate">{title}</span>
      </button>
    );
  }

  const openMenu = (e: React.MouseEvent<HTMLButtonElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    e.currentTarget.dispatchEvent(
      new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: box.left, clientY: box.bottom })
    );
  };
  const badge = hit?.match_in === "citation" ? "Citation" : hit?.match_in === "memo" ? "Memo" : null;

  return (
    <ContextMenu>
      <ContextMenuTrigger
        className={cn("group flex w-full items-center rounded-lg pr-1 text-[13px] transition-colors", look)}
      >
        <button
          type="button"
          onClick={() => onSelect(item)}
          aria-current={active ? "true" : undefined}
          title={item.question}
          className="flex min-w-0 flex-1 cursor-pointer flex-col rounded-lg py-1.5 pl-2.5 text-left"
        >
          <span className="w-full truncate">{title}</span>
          <span className="w-full truncate text-[11px] font-normal text-sidebar-foreground/55">{subtitle}</span>
          {hit && badge && (
            <span className="flex w-full items-center gap-1.5 text-[11px] font-normal text-sidebar-foreground/70">
              <span className="shrink-0 rounded border border-sidebar-border px-1 text-[10px] leading-4 text-sidebar-foreground/60">
                {badge}
              </span>
              {/* The match stays in view: the text before it gives way first, from its left end. */}
              <span className="flex min-w-0 flex-1 overflow-hidden whitespace-pre">
                <span dir="rtl" className="max-w-[35%] shrink-0 truncate">
                  <bdi dir="ltr">{hit.snippet.before}</bdi>
                </span>
                <span className="min-w-0 truncate">
                  <mark className="rounded-sm bg-citation-subtle text-citation">{hit.snippet.match}</mark>
                  {hit.snippet.after}
                </span>
              </span>
            </span>
          )}
        </button>
        <button
          type="button"
          onClick={openMenu}
          aria-label={`Options for ${title}`}
          aria-haspopup="menu"
          className="ml-0.5 cursor-pointer rounded p-1 text-sidebar-foreground/65 opacity-0 group-hover:opacity-100 hover:text-sidebar-accent-foreground focus-visible:opacity-100"
        >
          <MoreHorizontalIcon className="size-3.5" />
        </button>
      </ContextMenuTrigger>
      <ContextMenuContent className="w-52">
        <ContextMenuGroup>
          <ContextMenuItem onClick={() => window.location.assign(exportUrl(item, "docx"))}>
            <DownloadIcon />
            Export Word (.docx)
          </ContextMenuItem>
          <ContextMenuItem onClick={() => window.location.assign(exportUrl(item, "md"))}>
            <FileTextIcon />
            Export Markdown (.md)
          </ContextMenuItem>
        </ContextMenuGroup>
        {isUserChat(item) && (
          <>
            <ContextMenuSeparator />
            <ContextMenuGroup>
              <ContextMenuItem onClick={() => actions.onRename(item)}>
                <PencilIcon />
                Rename…
              </ContextMenuItem>
              <ContextMenuItem variant="destructive" onClick={() => actions.onDelete(item)}>
                <Trash2Icon />
                Delete…
              </ContextMenuItem>
            </ContextMenuGroup>
          </>
        )}
      </ContextMenuContent>
    </ContextMenu>
  );
}
