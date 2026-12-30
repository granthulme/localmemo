import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  BookOpenIcon,
  CpuIcon,
  DollarSignIcon,
  LockIcon,
} from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { SetupCard } from "@/components/SetupCard";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { fetchUsage, formatNumber } from "@/lib/api";
import type { Scope } from "@/lib/hash-route";
import { formatWhen } from "@/lib/matters";
import type { LocalSettings } from "@/lib/settings";
import { budgetStatus, formatUsd, parseBudgetInput } from "@/lib/spend";
import type { EnvironmentInfo, UsageSummary } from "@/lib/types";

interface SettingsViewProps {
  env?: EnvironmentInfo;
  settings: LocalSettings;
  /** The settings have been read from the server; until then they are the defaults and cannot be changed. */
  settingsReady: boolean;
  onUpdateSettings: (patch: Partial<LocalSettings>) => Promise<void>;
  scope: Scope;
  onViewDemo: () => void;
  onExitDemo: () => void;
}

/** Saves a change and says so, or says why it could not. Resolves to whether it was saved. */
type SaveSettings = (patch: Partial<LocalSettings>, done: string) => Promise<boolean>;

/** Value of the Select option that follows the server's recommendation. */
const RECOMMENDED = "__recommended__";

const CONTEXT_WINDOWS: Record<string, string> = {
  "32768": "32,768 tokens (low VRAM)",
  "65536": "65,536 tokens (recommended)",
  "131072": "131,072 tokens (16 GB+ memory)",
};

const ENFORCEMENT: Record<string, string> = {
  warn: "Soft warning (ask me first)",
  block: "Hard block (never send)",
};

const DEMO_NOTICE = "Demo mode is read-only. Exit the demo to see and change your own settings.";

const callCount = (n: number) => `${formatNumber(n)} Savant call${n === 1 ? "" : "s"}`;

function Kpi({ label, usd, note }: { label: string; usd: number; note: string }) {
  return (
    <div className="rounded-lg border border-border bg-background/60 p-3">
      <span className="text-[11px] text-muted-foreground">{label}</span>
      <div className="mt-1 font-mono text-xl font-semibold tabular-nums text-foreground">{formatUsd(usd)}</div>
      <span className="text-[10.5px] text-muted-foreground">{note}</span>
    </div>
  );
}

/** The month's totals, the monthly cap and the latest Savant calls, from the server's own ledger. */
function SpendPanel({ settings, ready, save }: { settings: LocalSettings; ready: boolean; save: SaveSettings }) {
  const usage = useQuery({ queryKey: ["usage"], queryFn: () => fetchUsage(), refetchOnMount: "always" });
  return (
    <>
      {usage.isLoading && <p className="text-xs text-muted-foreground">Loading…</p>}
      {usage.error && (
        <p className="text-xs text-destructive">
          {usage.error instanceof Error ? usage.error.message : "Could not load the spend."}
        </p>
      )}
      {usage.data && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Kpi label="Month-to-date" usd={usage.data.mtd.totalUsd} note="Estimated USD" />
          <Kpi label="Public law maps" usd={usage.data.mtd.publicUsd} note={callCount(usage.data.mtd.publicCount)} />
          <Kpi label="Client matter maps" usd={usage.data.mtd.clientUsd} note={callCount(usage.data.mtd.clientCount)} />
        </div>
      )}
      <BudgetEditor settings={settings} ready={ready} save={save} mtdUsd={usage.data?.mtd.totalUsd} />
      {usage.data && <SpendTables usage={usage.data} />}
    </>
  );
}

function BudgetEditor({
  settings,
  ready,
  save,
  mtdUsd,
}: {
  settings: LocalSettings;
  ready: boolean;
  save: SaveSettings;
  mtdUsd?: number;
}) {
  const cap = settings.monthlyBudgetUsd;
  const [budgetDraft, setBudgetDraft] = React.useState(String(cap));
  React.useEffect(() => setBudgetDraft(String(cap)), [cap]);

  // Only on blur or Enter, and an empty or invalid box is no change: clearing it must not turn a cap off.
  const commit = async () => {
    const next = parseBudgetInput(budgetDraft);
    if (next === null || next === cap) {
      setBudgetDraft(String(cap));
      return;
    }
    const done = next === 0 ? "Monthly cap turned off" : `Monthly cap set to ${formatUsd(next)}`;
    if (!(await save({ monthlyBudgetUsd: next }, done))) setBudgetDraft(String(cap));
  };

  const status = budgetStatus(mtdUsd ?? 0, 0, cap, settings.budgetEnforcement);
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-border bg-background/40 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="font-medium text-foreground">Monthly spend cap (USD)</span>
        <div className="flex flex-wrap items-center gap-2">
          <Input
            type="number"
            min={0}
            max={100000}
            step="any"
            value={budgetDraft}
            onChange={(e) => setBudgetDraft(e.target.value)}
            onBlur={() => void commit()}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.currentTarget.blur(); // the blur saves it
            }}
            disabled={!ready}
            aria-label="Monthly budget cap in USD"
            className="h-7 w-24 font-mono text-xs"
          />
          <Select
            value={settings.budgetEnforcement}
            onValueChange={(val) => {
              if (val === "warn" || val === "block")
                void save({ budgetEnforcement: val }, `Monthly cap: ${ENFORCEMENT[val].toLowerCase()}`);
            }}
            disabled={!ready}
          >
            <SelectTrigger size="sm" aria-label="What happens at the monthly cap" className="text-xs">
              <SelectValue>{(value: string) => ENFORCEMENT[value] ?? value}</SelectValue>
            </SelectTrigger>
            <SelectContent>
              <SelectGroup>
                {Object.entries(ENFORCEMENT).map(([value, label]) => (
                  <SelectItem key={value} value={value} className="text-xs">
                    {label}
                  </SelectItem>
                ))}
              </SelectGroup>
            </SelectContent>
          </Select>
        </div>
      </div>
      {cap > 0 ? (
        mtdUsd !== undefined && (
          <>
            <div className="flex h-2 w-full overflow-hidden rounded-full bg-muted">
              <div className="h-full bg-egress transition-all" style={{ width: `${status.pct}%` }} />
            </div>
            <div className="flex justify-between font-mono text-[10.5px] tabular-nums text-muted-foreground">
              <span>{status.pct.toFixed(1)}% used</span>
              <span>Remaining: {formatUsd(status.remainingUsd)}</span>
            </div>
          </>
        )
      ) : (
        <p className="text-[11px] text-muted-foreground">No cap: 0 turns it off.</p>
      )}
    </div>
  );
}

function SpendTables({ usage }: { usage: UsageSummary }) {
  const { rates } = usage;
  if (usage.entries.length === 0)
    return (
      <div className="rounded-lg border border-dashed border-border p-6 text-center text-xs text-muted-foreground">
        No Savant mapping calls recorded yet. Local research and follow-ups cost nothing.
      </div>
    );
  return (
    <>
      {usage.byMatter.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <h4 className="text-xs font-medium text-foreground">This month by matter</h4>
          <ul className="flex flex-col divide-y divide-border rounded-lg border border-border">
            {usage.byMatter.map((m) => (
              <li key={`${m.kind}/${m.targetId}`} className="flex items-center justify-between gap-3 px-3 py-2 text-xs">
                <span className="min-w-0 truncate text-foreground">{m.name}</span>
                <span className="shrink-0 font-mono text-[11px] tabular-nums text-muted-foreground">
                  {callCount(m.calls)} · {formatNumber(m.inputTokens + m.outputTokens)} tokens ·{" "}
                  <span className="text-foreground">{formatUsd(m.costUsd)}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="flex flex-col gap-1.5">
        <h4 className="text-xs font-medium text-foreground">Recent Savant calls</h4>
        <div className="max-h-96 overflow-y-auto rounded-lg border border-border">
          <Table>
            <TableHeader>
              <TableRow className="bg-muted/35 hover:bg-muted/35">
                <TableHead className="h-8 pl-3 text-[11px]">Date</TableHead>
                <TableHead className="h-8 text-[11px]">Matter</TableHead>
                <TableHead className="h-8 text-[11px]">Operation</TableHead>
                <TableHead className="h-8 text-right text-[11px]">Tokens</TableHead>
                <TableHead className="h-8 pr-3 text-right text-[11px]">Est. cost</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {usage.entries.map((e, i) => (
                <TableRow key={`${e.ts}/${i}`}>
                  <TableCell className="py-2 pl-3 font-mono text-[11px] text-muted-foreground">
                    {formatWhen(e.ts)}
                  </TableCell>
                  <TableCell className="max-w-48 truncate py-2 text-xs font-medium text-foreground">
                    {e.targetName}
                  </TableCell>
                  <TableCell className="py-2 text-xs text-muted-foreground">{e.operationLabel}</TableCell>
                  <TableCell className="py-2 text-right font-mono text-[11px] tabular-nums text-muted-foreground">
                    {e.estimated_tokens_only && "~"}
                    {formatNumber(e.input_tokens + e.output_tokens)}
                  </TableCell>
                  <TableCell className="py-2 pr-3 text-right font-mono text-xs tabular-nums text-foreground">
                    {formatUsd(e.estimated_cost_usd)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </div>

      <p className="text-[10.5px] text-muted-foreground">
        Estimated from list prices per million tokens: {formatUsd(rates.inputPerMillion)} input,{" "}
        {formatUsd(rates.cachedInputPerMillion)} cached input, {formatUsd(rates.outputPerMillion)} output (including
        reasoning). Your invoice may differ.
      </p>
    </>
  );
}

export function SettingsView({
  env,
  settings,
  settingsReady,
  onUpdateSettings,
  scope,
  onViewDemo,
  onExitDemo,
}: SettingsViewProps) {
  const inDemo = scope === "demo";
  const localModels = env?.local_models ?? [];
  const ollamaOnline = env?.ollama === "running";
  const save: SaveSettings = async (patch, done) => {
    try {
      await onUpdateSettings(patch);
      toast.success(done);
      return true;
    } catch (err) {
      toast.error(err instanceof Error && err.message ? err.message : "Could not save the setting.");
      return false;
    }
  };

  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto flex w-full max-w-[820px] flex-col gap-6 px-5 py-8">
        <div>
          <h2 className="font-serif text-2xl font-medium tracking-tight text-foreground">
            Settings
          </h2>
          <p className="text-xs text-muted-foreground">
            Set up the local model, and see what Savant mapping has cost.
          </p>
        </div>

        <SetupCard env={env} picked={settings.localModel} demo={inDemo} />

        {/* Local models */}
        <Card className="border-border bg-card shadow-2xs">
          <CardHeader className="pb-3">
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2 text-sm font-semibold">
                <CpuIcon className="size-4 text-local" />
                Local reading model (Ollama)
              </CardTitle>
              <Badge
                variant="outline"
                className={
                  ollamaOnline
                    ? "border-local-border bg-local-subtle font-mono text-[10px] text-local"
                    : "font-mono text-[10px] text-muted-foreground"
                }
              >
                {ollamaOnline
                  ? `${localModels.length} model${localModels.length === 1 ? "" : "s"} installed`
                  : "Ollama not running"}
              </Badge>
            </div>
            <CardDescription className="text-xs">
              Reads the document, writes the memo and answers your follow-ups,
              all on this computer.
            </CardDescription>
          </CardHeader>

          <CardContent>
            <FieldGroup>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Field>
                  <FieldLabel htmlFor="settings-local-model">
                    Default local model
                  </FieldLabel>
                  <Select
                    value={settings.localModel || RECOMMENDED}
                    onValueChange={(val) => {
                      if (!val) return;
                      if (val === RECOMMENDED) void save({ localModel: "" }, "Using the recommended model");
                      else void save({ localModel: val }, `Default local model set to ${val}`);
                    }}
                    disabled={!ollamaOnline || !settingsReady}
                  >
                    <SelectTrigger
                      id="settings-local-model"
                      className="w-full font-mono text-xs"
                    >
                      <SelectValue placeholder="Select Ollama model">
                        {(value: string) =>
                          value === RECOMMENDED ? `Recommended (${env?.default_model ?? "…"})` : value
                        }
                      </SelectValue>
                    </SelectTrigger>
                    <SelectContent>
                      <SelectGroup>
                        <SelectItem value={RECOMMENDED} className="font-mono text-xs">
                          Recommended (server default: {env?.default_model ?? "…"})
                        </SelectItem>
                        {localModels.map((m) => (
                          <SelectItem
                            key={m}
                            value={m}
                            className="font-mono text-xs"
                          >
                            {m}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                    </SelectContent>
                  </Select>
                  <FieldDescription>
                    {env?.recommendation.model
                      ? `Recommended for this computer: ${env.recommendation.model} (${env.recommendation.reason}).`
                      : "Qwen3.5 4B (~5–10 min on an 8 GB GPU) or 9B (~30 min on 16 GB unified memory)."}
                  </FieldDescription>
                </Field>

                <Field>
                  <FieldLabel htmlFor="settings-ctx">
                    Local context window
                  </FieldLabel>
                  <Select
                    value={String(settings.contextWindow)}
                    onValueChange={(val) => {
                      if (!val) return;
                      void save({ contextWindow: Number(val) }, "Local context window updated");
                    }}
                    disabled={!settingsReady}
                  >
                    <SelectTrigger
                      id="settings-ctx"
                      className="w-full font-mono text-xs"
                    >
                      <SelectValue>
                        {(value: string) => CONTEXT_WINDOWS[value] ?? `${formatNumber(Number(value))} tokens`}
                      </SelectValue>
                    </SelectTrigger>
                    <SelectContent>
                      <SelectGroup>
                        {Object.entries(CONTEXT_WINDOWS).map(([value, label]) => (
                          <SelectItem key={value} value={value} className="font-mono text-xs">
                            {label}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                    </SelectContent>
                  </Select>
                  <FieldDescription>
                    Used for local research and follow-ups (each statutory unit
                    is read in a fresh context). Redaction and OCR checks always
                    use 8,192 tokens.
                  </FieldDescription>
                </Field>
              </div>
              {inDemo && <p className="text-xs text-muted-foreground">{DEMO_NOTICE}</p>}

              <Separator />

              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2 text-foreground">
                  <LockIcon className="size-3.5 text-local" />
                  <span className="font-medium">
                    Pre-send redaction verification
                  </span>
                </div>
                <Badge
                  variant="outline"
                  className="border-local-border bg-local-subtle font-mono text-[10px] text-local"
                >
                  Always enforced
                </Badge>
              </div>
            </FieldGroup>
          </CardContent>
        </Card>

        {/* Savant spend */}
        <Card className="border-border bg-card shadow-2xs">
          <CardHeader className="pb-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2 text-sm font-semibold">
                <DollarSignIcon className="size-4 text-egress" />
                Savant mapping spend
              </CardTitle>
            </div>
            <CardDescription className="text-xs">
              Savant maps each document once. Research and follow-ups run on
              this computer and cost nothing.
            </CardDescription>
          </CardHeader>

          <CardContent className="flex flex-col gap-4">
            {inDemo ? (
              <p className="text-xs text-muted-foreground">{DEMO_NOTICE}</p>
            ) : (
              <SpendPanel settings={settings} ready={settingsReady} save={save} />
            )}
          </CardContent>
        </Card>

        {/* The permanent way into (and out of) the demo after the launch screen is gone */}
        {(inDemo || env?.demo_available) && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-border px-4 py-3 text-xs">
            <p className="flex min-w-0 flex-1 items-start gap-2 text-muted-foreground">
              <BookOpenIcon className="mt-0.5 size-3.5 shrink-0 text-citation" />
              <span>
                <span className="font-medium text-foreground">Demo mode</span> · Eighteen public-law questions with
                each reader&apos;s answer, its grade, and the answer key (read-only).
              </span>
            </p>
            <Button type="button" variant="outline" size="sm" onClick={inDemo ? onExitDemo : onViewDemo}>
              {inDemo ? "Exit demo" : "Open demo"}
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
