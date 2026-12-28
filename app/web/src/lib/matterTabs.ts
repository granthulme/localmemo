// Where a client matter's page puts its map panel, and which tab it opens on. Zero imports, so node --test can
// run it directly (app/web/tests/matter-tabs.test.mjs).

export type MatterTab = "questions" | "files" | "redaction" | "memos";

/** The map panel sits above the tabs while the matter needs attention, and inside Files once mapped. */
export function pinMapPanel(
  matter: { kind: string; files: unknown[]; mapStatus: string },
  mapping: boolean
): boolean {
  return (
    matter.kind === "client_matter" && matter.files.length > 0 && (mapping || matter.mapStatus !== "mapped")
  );
}

export function defaultMatterTab(
  matter: { files: unknown[]; mapStatus: string; questions?: unknown[]; intake?: { open: unknown[] } },
  mapping: boolean
): MatterTab {
  if (
    matter.files.length === 0 ||
    mapping ||
    matter.mapStatus === "awaiting_review" ||
    matter.mapStatus === "failed"
  ) {
    return "files";
  }
  if ((matter.questions?.length ?? 0) > 0 || (matter.intake?.open.length ?? 0) > 0) return "questions";
  return "files";
}
