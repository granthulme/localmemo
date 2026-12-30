// Savant spend, split into public-law and client-matter maps. Zero imports, so node --test can run it directly
// (app/web/tests/spend.test.mjs).

export function computeSpendSummary(rows: ReadonlyArray<{ operation: string; costUsd: number }>) {
  const sum = { total: 0, publicSpend: 0, publicCount: 0, clientSpend: 0, clientCount: 0 };
  for (const row of rows) {
    sum.total += row.costUsd;
    if (row.operation.toLowerCase().includes("public")) {
      sum.publicSpend += row.costUsd;
      sum.publicCount += 1;
    } else {
      sum.clientSpend += row.costUsd;
      sum.clientCount += 1;
    }
  }
  return sum;
}

/** A map can cost a fraction of a cent, so small amounts keep four decimals. */
export function formatUsd(usd: number | null | undefined): string {
  if (usd == null || !Number.isFinite(usd) || usd <= 0) return "$0.00";
  if (usd < 0.0001) return "<$0.0001";
  return `$${usd.toFixed(usd < 0.01 ? 4 : 2)}`;
}

/** The typed monthly cap, or null when it is empty or not allowed. Only a typed 0 turns the cap off. */
export function parseBudgetInput(raw: string, maxUsd = 100_000): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const n = Number(trimmed);
  if (!Number.isFinite(n) || n < 0 || n > maxUsd) return null;
  return Math.round(n * 100) / 100;
}

/** Where a send of `estimatedUsd` would leave the month. A cap of 0 is no cap. The server decides; this only shows it
 * beforehand. */
export function budgetStatus(
  mtdUsd: number,
  estimatedUsd: number,
  budgetUsd: number,
  enforcement: "warn" | "block"
) {
  const projectedUsd = Math.round((mtdUsd + estimatedUsd) * 1e6) / 1e6;
  const exceeded = budgetUsd > 0 && projectedUsd > budgetUsd;
  return {
    exceeded,
    blocked: exceeded && enforcement === "block",
    warnOnly: exceeded && enforcement === "warn",
    projectedUsd,
    remainingUsd: budgetUsd > 0 ? Math.max(0, budgetUsd - projectedUsd) : 0,
    pct: budgetUsd > 0 ? Math.min(100, (projectedUsd / budgetUsd) * 100) : 0,
  };
}
