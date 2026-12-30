// Run (Node >= 22.18):  node --test app/web/tests/spend.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const { budgetStatus, computeSpendSummary, formatUsd, parseBudgetInput } = await import(
  pathToFileURL(path.join(here, "../src/lib/spend.ts")).href
);

test("small amounts keep four decimals", () => {
  const shown = [0, 0.00001, 0.004, 0.01, 12.5, -1, NaN, Infinity, null, undefined].map((n) => formatUsd(n));
  assert.deepEqual(shown, [
    "$0.00", "<$0.0001", "$0.0040", "$0.01", "$12.50", "$0.00", "$0.00", "$0.00", "$0.00", "$0.00",
  ]);
});

test("only a typed 0 turns the cap off; empty or invalid text is no change", () => {
  const parsed = ["", "   ", "0", "25.50", " 10.129 ", "-5", "100001", "100000", "abc"].map((s) => parseBudgetInput(s));
  assert.deepEqual(parsed, [null, null, 0, 25.5, 10.13, null, null, 100000, null]);
});

test("a send is held against the month's spend and the cap", () => {
  const under = budgetStatus(2, 1, 10, "block");
  assert.deepEqual(under, {
    exceeded: false, blocked: false, warnOnly: false, projectedUsd: 3, remainingUsd: 7, pct: 30,
  });
  const off = budgetStatus(500, 1, 0, "block");
  assert.deepEqual([off.exceeded, off.blocked, off.pct], [false, false, 0]);
  const warn = budgetStatus(9.5, 1, 10, "warn");
  assert.deepEqual([warn.exceeded, warn.blocked, warn.warnOnly, warn.remainingUsd, warn.pct], [true, false, true, 0, 100]);
  const block = budgetStatus(9.5, 1, 10, "block");
  assert.deepEqual([block.exceeded, block.blocked, block.warnOnly], [true, true, false]);
  assert.equal(budgetStatus(9, 1, 10, "block").exceeded, false); // reaching the cap is not going over it
});

test("public maps and client maps are counted apart, though both say 'map'", () => {
  const s = computeSpendSummary([
    { operation: "Initial 4M-context map (public)", costUsd: 2.46 },
    { operation: "Initial 4M-context map (Public)", costUsd: 2.97 },
    { operation: "Client matter map, after review", costUsd: 0.06 },
  ]);
  assert.equal(s.total.toFixed(2), "5.49");
  assert.equal(s.publicSpend.toFixed(2), "5.43");
  assert.equal(s.publicCount, 2);
  assert.equal(s.clientSpend.toFixed(2), "0.06");
  assert.equal(s.clientCount, 1);
});

test("an empty ledger is all zeros", () => {
  assert.deepEqual(computeSpendSummary([]), {
    total: 0,
    publicSpend: 0,
    publicCount: 0,
    clientSpend: 0,
    clientCount: 0,
  });
});
