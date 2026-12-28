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
