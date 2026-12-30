import * as React from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { AlertTriangleIcon, ExternalLinkIcon, Loader2Icon, SearchIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { formatNumber } from "@/lib/api";
import { fetchFileText, type CaseFileItem } from "@/lib/matters";
import { rawFileUrl } from "@/lib/ocr";
import { cn } from "@/lib/utils";

/** Lines loaded at a time, and how many are shown before a search result. */
const PAGE = 200;
const LEAD = 20;

interface FilePreviewDialogProps {
  matterId: string;
  file: CaseFileItem;
  /** Changes when the matter does, so text read again or corrected is loaded anew. */
  version: string;
  onClose: () => void;
}

/** A case file's extracted text, exactly as research and redaction read it. It never leaves this computer. */
export function FilePreviewDialog({ matterId, file, version, onClose }: FilePreviewDialogProps) {
  const [q, setQ] = React.useState("");
  const [debounced, setDebounced] = React.useState("");
  const [target, setTarget] = React.useState<number | null>(null);
  const targetRef = React.useRef<HTMLLIElement | null>(null);
  React.useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 250);
    return () => clearTimeout(t);
  }, [q]);

  const start = target === null ? 1 : Math.max(1, target - LEAD);
  const text = useInfiniteQuery({
    queryKey: ["file-text", matterId, file.id, version, start],
    queryFn: ({ pageParam, signal }) => fetchFileText(matterId, file.id, pageParam, signal),
    initialPageParam: { from: start, count: PAGE },
    getNextPageParam: (page) => (page.last < page.total ? { from: page.last + 1, count: PAGE } : undefined),
    getPreviousPageParam: (page) =>
      page.first > 1
        ? { from: Math.max(1, page.first - PAGE), count: Math.min(PAGE, page.first - 1) }
        : undefined,
  });
  const search = useQuery({
    queryKey: ["file-search", matterId, file.id, version, debounced],
    queryFn: ({ signal }) => fetchFileText(matterId, file.id, { count: 1, q: debounced }, signal),
    enabled: debounced.length > 0,
  });

  const pages = text.data?.pages ?? [];
  const info = pages[0];
  const loaded = pages.length > 0;
  React.useEffect(() => {
    if (loaded) targetRef.current?.scrollIntoView({ block: "center" });
  }, [target, loaded]);

  const matches = debounced ? search.data?.matches : undefined;
  const matchesTotal = search.data?.matchesTotal ?? 0;
  const error = text.error ?? search.error;

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="flex h-[85vh] flex-col sm:max-w-3xl">
        <DialogHeader className="pr-8">
          <DialogTitle className="truncate">{file.name}</DialogTitle>
          <DialogDescription className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
            <span>
              The text read from this file
              {info && `: ${formatNumber(info.total)} lines, ${formatNumber(info.chars)} characters`}.
            </span>
            {info?.hasRaw && (
              <a
                href={rawFileUrl(matterId, file.id)}
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center gap-1 font-medium text-citation hover:underline"
              >
                <ExternalLinkIcon className="size-3.5" />
                Open original
              </a>
            )}
          </DialogDescription>
        </DialogHeader>

        {(info?.extractWarnings.length ?? 0) > 0 && (
          <ul className="flex shrink-0 flex-col gap-1 rounded-lg border border-egress-border bg-egress-subtle/50 px-3 py-2 text-[11px] text-egress">
            {info?.extractWarnings.map((w) => (
              <li key={w} className="flex items-start gap-1.5">
                <AlertTriangleIcon className="mt-0.5 size-3 shrink-0" />
                {w}
              </li>
            ))}
          </ul>
        )}

        <div className="relative shrink-0">
          <SearchIcon className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            maxLength={200}
            placeholder="Search this file"
            aria-label="Search this file"
            className="h-8 pl-8 text-xs"
          />
        </div>
        {matches && (
          <div className="flex shrink-0 flex-col gap-1">
            <p className="text-[11px] text-muted-foreground">
              {matchesTotal === 0
                ? "No line has this text."
                : `${formatNumber(matchesTotal)} line${matchesTotal === 1 ? "" : "s"}${
                    matchesTotal > matches.length ? `, the first ${matches.length} shown` : ""
                  }`}
            </p>
            {matches.length > 0 && (
              <ul className="max-h-36 overflow-y-auto rounded-lg border border-border">
                {matches.map((m) => (
                  <li key={m.line}>
                    <button
                      type="button"
                      onClick={() => setTarget(m.line)}
                      className={cn(
                        "flex w-full cursor-pointer items-baseline gap-2 px-2.5 py-1 text-left text-xs hover:bg-muted",
                        m.line === target && "bg-muted"
                      )}
                    >
                      <span className="shrink-0 font-mono text-[11px] text-muted-foreground">{m.line}</span>
                      <span className="min-w-0 truncate">{m.text}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}

        {error && (
          <p className="shrink-0 text-xs text-destructive">
            {error instanceof Error ? error.message : "Could not load the text."}
          </p>
        )}

        <div className="min-h-0 flex-1 overflow-y-auto rounded-lg border border-border bg-background/60 py-2">
          {text.isLoading && (
            <p className="flex items-center gap-2 px-3 text-xs text-muted-foreground">
              <Loader2Icon className="size-3.5 animate-spin" />
              Loading…
            </p>
          )}
          {text.hasPreviousPage && (
            <div className="flex justify-center pb-2">
              <Button
                type="button"
                variant="outline"
                size="xs"
                disabled={text.isFetching}
                onClick={() => void text.fetchPreviousPage()}
              >
                Load earlier
              </Button>
            </div>
          )}
          <ol className="font-mono text-[11.5px] leading-5">
            {pages.flatMap((page) =>
              page.lines.map((line, i) => {
                const n = page.first + i;
                return (
                  <li
                    key={n}
                    ref={n === target ? targetRef : undefined}
                    className={cn("flex gap-3 px-3", n === target && "bg-egress-subtle")}
                  >
                    <span className="w-12 shrink-0 text-right text-muted-foreground select-none">{n}</span>
                    <span className="min-w-0 flex-1 break-words whitespace-pre-wrap">{line}</span>
                  </li>
                );
              })
            )}
          </ol>
          {text.hasNextPage && (
            <div className="flex justify-center pt-2">
              <Button
                type="button"
                variant="outline"
                size="xs"
                disabled={text.isFetching}
                onClick={() => void text.fetchNextPage()}
              >
                Load more
              </Button>
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
