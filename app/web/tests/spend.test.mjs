// Run (Node >= 22.18):  node --test app/web/tests/spend.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const { computeSpendSummary } = await import(pathToFileURL(path.join(here, "../src/lib/spend.ts")).href);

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
