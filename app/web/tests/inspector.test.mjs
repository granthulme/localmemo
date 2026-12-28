// Run (Node >= 22.18):  node --test app/web/tests/inspector.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const { inspectorTab, formatMatterEgress } = await import(
  pathToFileURL(path.join(here, "../src/lib/inspector.ts")).href
);

test("inspectorTab: Details on a local chat clears the tab", () => {
  assert.equal(inspectorTab("overview", null), null);
});

test("inspectorTab: Details on an evaluation returns to its reader", () => {
  assert.equal(inspectorTab("overview", "sonnet"), "reader:sonnet");
});

test("inspectorTab: memo and privacy", () => {
  for (const reader of [null, "sonnet"]) {
    assert.equal(inspectorTab("memo", reader), "memo");
    assert.equal(inspectorTab("egress", reader), "sent");
  }
});

const CHAT = "This chat and its follow-ups sent 0 chars.";
const utc = { timeZone: "UTC" };

test("formatMatterEgress: each combination of what was recorded", () => {
  const mapped_at = "2026-12-24T23:37:35Z";
  assert.equal(
    formatMatterEgress({ outbound_chars: 41210, mapped_at }, utc),
    `Latest approved send to Savant for this matter: 41,210 chars on Dec 24, 2026. ${CHAT}`
  );
  assert.equal(
    formatMatterEgress({ outbound_chars: 41210, mapped_at: null }, utc),
    `Latest approved send to Savant for this matter: 41,210 chars. ${CHAT}`
  );
  assert.equal(
    formatMatterEgress({ outbound_chars: null, mapped_at }, utc),
    `Latest approved send to Savant for this matter on Dec 24, 2026. ${CHAT}`
  );
  assert.equal(
    formatMatterEgress({ outbound_chars: null, mapped_at: null }, utc),
    `This matter was mapped by Savant after your approval. ${CHAT}`
  );
});

test("formatMatterEgress: the date follows the time zone", () => {
  assert.match(
    formatMatterEgress({ outbound_chars: 0, mapped_at: "2026-12-24T23:37:35Z" }, { timeZone: "Australia/Sydney" }),
    /: 0 chars on Dec 25, 2026\./
  );
});
