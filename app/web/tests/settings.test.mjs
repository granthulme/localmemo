// Run (Node >= 22.18):  node --test app/web/tests/settings.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const { buildMigrationPatch } = await import(
  pathToFileURL(path.join(here, "../src/lib/settingsMigration.ts")).href
);

test("v2 values are brought over, without the keys only the browser had", () => {
  assert.deepEqual(
    buildMigrationPatch(
      {
        localModel: "qwen3.5:9b",
        localModelExplicit: true,
        contextWindow: 32768,
        monthlyBudgetUsd: 12.346,
        budgetEnforcement: "block",
        strictRedactionCheck: true,
      },
      2
    ),
    { localModel: "qwen3.5:9b", contextWindow: 32768, monthlyBudgetUsd: 12.35, budgetEnforcement: "block" }
  );
});

test("a model counts only when the user picked it", () => {
  assert.equal(buildMigrationPatch({ localModel: "qwen3.5:9b", localModelExplicit: false }, 2), null);
  assert.equal(buildMigrationPatch({ localModel: "qwen3.5:9b" }, 2), null);
  assert.equal(buildMigrationPatch({ localModel: "qwen3.5:4b" }, 1), null); // v1 saved this by itself
  assert.deepEqual(buildMigrationPatch({ localModel: "qwen3.5:9b" }, 1), { localModel: "qwen3.5:9b" });
  assert.deepEqual(buildMigrationPatch({ localModel: "qwen3.5:4b", localModelExplicit: true }, 2), {
    localModel: "qwen3.5:4b",
  });
});

test("a value the server would refuse is dropped, and the others are kept", () => {
  assert.deepEqual(
    buildMigrationPatch(
      { localModel: "../x", localModelExplicit: true, contextWindow: 12345, monthlyBudgetUsd: 20 },
      2
    ),
    { monthlyBudgetUsd: 20 }
  );
  for (const bad of [-1, 100001, NaN, Infinity, "20", null])
    assert.deepEqual(buildMigrationPatch({ contextWindow: 131072, monthlyBudgetUsd: bad }, 2), {
      contextWindow: 131072,
    });
  for (const bad of ["..", ".", "a b", "a/b", "x".repeat(121), 7])
    assert.equal(buildMigrationPatch({ localModel: bad, localModelExplicit: true }, 2), null);
  assert.equal(buildMigrationPatch({ budgetEnforcement: "never" }, 2), null);
});

test("a cap of 0 is a choice, and is brought over", () => {
  assert.deepEqual(buildMigrationPatch({ monthlyBudgetUsd: 0 }, 2), { monthlyBudgetUsd: 0 });
});

test("nothing but defaults is nothing to bring over", () => {
  assert.equal(buildMigrationPatch(null, 2), null);
  assert.equal(buildMigrationPatch({}, 1), null);
  assert.equal(
    buildMigrationPatch(
      { localModel: "", localModelExplicit: false, contextWindow: 65536, monthlyBudgetUsd: 50, strictRedactionCheck: true },
      2
    ),
    null
  );
});
