// Run (Node >= 22.18):  node --test app/web/tests/matter-tabs.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { pathToFileURL, fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const { pinMapPanel, defaultMatterTab } = await import(
  pathToFileURL(path.join(here, "../src/lib/matterTabs.ts")).href
);

const STATUSES = ["pending", "needs_remap", "mapping", "awaiting_review", "sending", "mapped", "failed"];
const matter = (over = {}) => ({
  kind: "client_matter",
  files: [{}],
  mapStatus: "mapped",
  questions: [],
  intake: { open: [] },
  ...over,
});

test("pinMapPanel: pinned in every status but a calm map", () => {
  for (const mapStatus of STATUSES) {
    for (const paused of [true, false]) {
      assert.equal(pinMapPanel(matter({ mapStatus, paused }), false), mapStatus !== "mapped", mapStatus);
      assert.equal(pinMapPanel(matter({ mapStatus, paused }), true), true, `${mapStatus}, mapping`);
    }
  }
});

test("pinMapPanel: never without files, nor for a public authority", () => {
  for (const mapStatus of STATUSES) {
    for (const mapping of [true, false]) {
      assert.equal(pinMapPanel(matter({ mapStatus, files: [] }), mapping), false);
      assert.equal(pinMapPanel(matter({ mapStatus, kind: "public_authority" }), mapping), false);
    }
  }
});

test("defaultMatterTab: files when there is nothing to answer", () => {
  for (const mapStatus of STATUSES) {
    for (const mapping of [true, false]) {
      assert.equal(defaultMatterTab(matter({ mapStatus }), mapping), "files");
    }
  }
  assert.equal(defaultMatterTab({ files: [{}], mapStatus: "mapped" }, false), "files");
});

test("defaultMatterTab: open questions lead, unless the map needs attention or is running", () => {
  for (const over of [{ questions: [{}] }, { intake: { open: ["q1"] } }]) {
    for (const paused of [true, false]) {
      for (const mapStatus of STATUSES) {
        const files = mapStatus === "awaiting_review" || mapStatus === "failed";
        const m = matter({ mapStatus, paused, ...over });
        assert.equal(defaultMatterTab(m, false), files ? "files" : "questions", mapStatus);
        assert.equal(defaultMatterTab(m, true), "files");
      }
    }
  }
});

test("defaultMatterTab: a matter with no files opens on files", () => {
  assert.equal(defaultMatterTab(matter({ files: [], intake: { open: ["q1"] }, questions: [{}] }), false), "files");
});
