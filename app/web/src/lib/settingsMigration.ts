// Settings this browser kept before the server did, as a patch for PATCH /api/settings. Zero imports, so node --test
// can run it directly (app/web/tests/settings.test.mjs).

export interface ServerSettingsPatch {
  localModel: string;
  contextWindow: number;
  monthlyBudgetUsd: number;
  budgetEnforcement: "warn" | "block";
}

const SAFE_MODEL = /^[A-Za-z0-9._:-]+$/;
const CONTEXT_WINDOWS = [32768, 65536, 131072];
const DEFAULTS = { contextWindow: 65536, monthlyBudgetUsd: 50, budgetEnforcement: "warn" };

/** The model the user picked, or "". v1 saved "qwen3.5:4b" on first load whether or not they chose it; v2 says. */
function pickedModel(raw: Record<string, unknown>, version: 1 | 2): string {
  const model = typeof raw.localModel === "string" ? raw.localModel.trim() : "";
  const picked = version === 2 ? raw.localModelExplicit === true : model !== "qwen3.5:4b";
  const valid = model.length <= 120 && model !== "." && model !== ".." && SAFE_MODEL.test(model);
  return picked && valid ? model : "";
}

/** The values worth keeping, each checked as the server does, so one stale value cannot refuse the rest. Null when
 * there are none. */
export function buildMigrationPatch(
  raw: Record<string, unknown> | null,
  version: 1 | 2
): Partial<ServerSettingsPatch> | null {
  if (!raw || typeof raw !== "object") return null;
  const patch: Partial<ServerSettingsPatch> = {};
  const model = pickedModel(raw, version);
  if (model) patch.localModel = model;
  const { contextWindow, monthlyBudgetUsd, budgetEnforcement } = raw;
  if (
    typeof contextWindow === "number" &&
    CONTEXT_WINDOWS.includes(contextWindow) &&
    contextWindow !== DEFAULTS.contextWindow
  )
    patch.contextWindow = contextWindow;
  if (typeof monthlyBudgetUsd === "number" && monthlyBudgetUsd >= 0 && monthlyBudgetUsd <= 100_000) {
    const rounded = Math.round(monthlyBudgetUsd * 100) / 100;
    if (rounded !== DEFAULTS.monthlyBudgetUsd) patch.monthlyBudgetUsd = rounded;
  }
  if (
    (budgetEnforcement === "warn" || budgetEnforcement === "block") &&
    budgetEnforcement !== DEFAULTS.budgetEnforcement
  )
    patch.budgetEnforcement = budgetEnforcement;
  return Object.keys(patch).length > 0 ? patch : null;
}
