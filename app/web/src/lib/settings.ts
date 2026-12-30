import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { fetchSettings, patchSettings } from "./api";
import type { Scope } from "./hash-route";
import { buildMigrationPatch } from "./settingsMigration";
import type { LocalSettings } from "./types";

export type { LocalSettings } from "./types";

// Where this browser kept its settings before the server did.
const OLD_KEYS = [
  { key: "localmemo-settings-v2", version: 2 },
  { key: "incamera-settings-v1", version: 1 },
] as const;

const DEFAULT_SETTINGS: LocalSettings = {
  localModel: "",
  contextWindow: 65536,
  monthlyBudgetUsd: 50,
  budgetEnforcement: "warn",
};

function readOldSettings(): Partial<LocalSettings> | null {
  try {
    for (const { key, version } of OLD_KEYS) {
      const raw = window.localStorage.getItem(key);
      if (raw) return buildMigrationPatch(JSON.parse(raw) as Record<string, unknown>, version);
    }
  } catch {
    // no storage, or not JSON: nothing to bring over
  }
  return null;
}

function dropOldSettings() {
  try {
    for (const { key } of OLD_KEYS) window.localStorage.removeItem(key);
  } catch {
    // ignore storage errors
  }
}

/** The settings the server keeps (settings.json). The demo never reads or changes them. */
export function useLocalSettings(scope: Scope) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ["settings"],
    queryFn: fetchSettings,
    enabled: scope === "workspace",
  });

  const updateSettings = React.useCallback(
    async (patch: Partial<LocalSettings>): Promise<void> => {
      const saved = await patchSettings(patch);
      queryClient.setQueryData(["settings"], saved);
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
      void queryClient.invalidateQueries({ queryKey: ["env"] });
    },
    [queryClient]
  );

  // Once: nothing is saved on the server yet, so bring over what this browser kept.
  const migrated = React.useRef(false);
  const unsaved = scope === "workspace" && query.data?.persisted === false;
  React.useEffect(() => {
    if (!unsaved || migrated.current) return;
    migrated.current = true;
    const patch = readOldSettings();
    if (!patch) return;
    updateSettings(patch).then(dropOldSettings, (err: unknown) => {
      const why = err instanceof Error && err.message ? ` (${err.message})` : "";
      toast.error(`Your earlier settings could not be moved to the server${why}.`);
    });
  }, [unsaved, updateSettings]);

  const data = scope === "workspace" ? query.data : undefined;
  return { settings: data ?? DEFAULT_SETTINGS, settingsReady: Boolean(data), updateSettings };
}
