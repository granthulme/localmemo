import * as React from "react";
import { ArrowRightIcon, BookOpenIcon } from "lucide-react";
import { docBadgeLabel, docShortName } from "@/lib/api";
import type { RunItemSummary } from "@/lib/types";
import { cn } from "@/lib/utils";

const GRADE_STYLE: Record<string, string> = {
  pass: "border-local-border bg-local-subtle text-local",
  partial: "border-egress-border bg-egress-subtle text-egress",
  fail: "border-destructive/40 bg-destructive/10 text-destructive",
};

function GradePill({ label, grade }: { label: string; grade: string | null }) {
  const style = grade ? GRADE_STYLE[grade] : undefined;
  return (
    <span
      className={cn(
        "rounded-full border px-2 py-0.5 text-[11px] font-medium",
        style ?? "border-border bg-muted/50 text-muted-foreground"
      )}
    >
      {label}: {style ? grade : "—"}
    </span>
  );
}

interface DemoLandingProps {
  items: RunItemSummary[];
  isLoading: boolean;
  error: Error | null;
  onSelectItem: (item: RunItemSummary) => void;
}

/** The demo's home: the eighteen test questions. */
export function DemoLanding({
  items,
  isLoading,
  error,
  onSelectItem,
}: DemoLandingProps) {
  const [doc, setDoc] = React.useState<string | null>(null);
  const docs = [...new Set(items.map((it) => it.doc))];
  const shown = doc ? items.filter((it) => it.doc === doc) : items;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-5 py-8">
        <div>
          <h2 className="font-serif text-2xl font-medium tracking-tight">
            Demo examples
          </h2>
          <p className="text-xs text-muted-foreground">
            Eighteen questions on public law. Open one to read what Sonnet,
            Savant and Gemini each answered, with the grade each received, and
            compare it to the answer key.
          </p>
        </div>

        {isLoading && (
          <p className="text-sm text-muted-foreground">Loading examples…</p>
        )}
        {error && (
          <p className="text-sm text-destructive">
            Could not load the demo: {error.message}
          </p>
        )}

        {docs.length > 0 && (
          <div role="group" aria-label="Filter by statute" className="flex flex-wrap gap-1.5">
            {[null, ...docs].map((d) => (
              <button
                key={d ?? "all"}
                type="button"
                aria-pressed={doc === d}
                onClick={() => setDoc(d)}
                className={cn(
                  "cursor-pointer rounded-full border px-3 py-1 text-xs transition-colors",
                  doc === d
                    ? "border-ring bg-muted font-medium text-foreground"
                    : "border-border text-muted-foreground hover:bg-muted/50 hover:text-foreground"
                )}
              >
                {d ? docBadgeLabel(d) : "All"}
              </button>
            ))}
          </div>
        )}

        <div className="flex flex-col gap-3">
          {shown.map((item) => (
            <button
              key={`${item.run}/${item.id}`}
              type="button"
              onClick={() => onSelectItem(item)}
              className="flex cursor-pointer flex-col gap-2 rounded-2xl border border-border bg-card p-5 text-left transition-colors hover:bg-accent focus-visible:outline-2 focus-visible:outline-ring"
            >
              <span className="flex items-center gap-2 text-[11px] text-muted-foreground">
                <BookOpenIcon className="size-3.5" />
                {docShortName(item.doc)}
              </span>
              <span className="text-sm font-semibold">
                {item.title ?? item.id}
              </span>
              {item.grades && item.grades.length > 0 && (
                <span className="flex flex-wrap gap-1.5">
                  {item.grades.map((g) => (
                    <GradePill key={g.label} label={g.label} grade={g.grade} />
                  ))}
                </span>
              )}
              <span className="line-clamp-2 text-xs italic text-muted-foreground/80">
                {item.question}
              </span>
              <span className="mt-1 flex items-center gap-1 text-xs font-medium text-citation">
                Open
                <ArrowRightIcon className="size-3.5" />
              </span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
