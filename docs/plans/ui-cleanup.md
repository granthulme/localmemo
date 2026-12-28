# Plan: Web UI de-noising, bug fixes, and layout cleanup

## Context

A visual and codebase audit of `app/web/src/` (Obsidian & Gold theme, React 19, Vite, Tailwind v4, Base UI + shadcn/ui) surfaced concrete bugs, stale/leaked copy, heavy repetition of privacy status banners, and cluttered single-column layouts across the five major views:

1. **New Research / Home** (`AskChatView.tsx`, `ChatSidebar.tsx`, `ChatHeader.tsx`, `MatterRow.tsx`)
2. **Research Thread & Inspector** (`ChatThread.tsx`, `InspectorPanel.tsx`, `ChatHeader.tsx`, `App.tsx`)
3. **Matter Detail** (`MatterDetailView.tsx`, `MapQuestions.tsx`, `ChatHeader.tsx`)
4. **Override Explorer** (`OverrideExplorer.tsx`)
5. **Settings** (`SettingsView.tsx`, `SetupCard.tsx`, `OcrCard.tsx`), plus copy/UI polish on `LaunchScreen.tsx` and `DemoLanding.tsx`.

### Verified current state

- **Backend & API shapes (unchanged):**
  - `app/server.py` (`STATIC = _APP / "web" / "dist"`) serves the committed React build directly (as documented in `README.md`).
  - `GET /api/runs` returns `RunGroup[]` where each `RunItemSummary` (`app/web/src/lib/types.ts`) has `{ run, model, id, doc, question, set, readers, title?, summary? }`. It does **not** include passage counts. `run` stamps follow `YYYYMMDDTHHMMSSZ-chat` (e.g. `20261226T061315Z-chat`).
  - `GET /api/matters` returns `{ public: Matter[], client: Matter[] }`. Client matters (`app/web/src/lib/matters.ts`) carry `estimatedTokens`, `inputTokens`, `mappedAt`, `files`, `questions`, `paused`, `intake`, `mapStatus`, `review`, `outboundChars`, `entities`, `neverRedact`, and `exactRedactions`.
  - `GET /api/item/<run>/<model>/<id>` returns `ItemDetail` (`app/web/src/lib/types.ts`) including `doc`, `doc_title`, `doc_chars`, `kind`, `memo`, `build`, `units`, `readers`, `followups`, `sent_total`, `egress` (`{ kind: "matter", outbound_chars: number | null, mapped_at: string | null }`), and `map_hash`.
- **Select component (`app/web/src/components/ui/select.tsx`):** Wraps `@base-ui/react/select` (`^1.0.0`). `SelectValue` renders raw `value` strings (`"__recommended__"`, `"65536"`) unless given a label `children` render function `(value) => ReactNode`.
- **Tabs component (`app/web/src/components/ui/tabs.tsx`):** Wraps `@base-ui/react/tabs`. `Tabs.Panel` defaults to `keepMounted={false}`, so inactive panels unmount unless `keepMounted` is explicitly set.
- **Inspector tab bug (`app/web/src/App.tsx`, `handleInspectorViewChange`):** For `"overview"`, `handleInspectorViewChange` sets `tab` to `reader:${activeReader}` when `activeReader` is truthy, else leaves `prev.tab` unchanged. On local chats (`activeReader === null`), once `tab` is `"memo"` or `"sent"`, clicking back to Overview/Details does nothing.
- **OCR scroll hook (`app/web/src/lib/ocr.ts`, `OcrCard.tsx`):** `openOcrSettings()` sets a pending flag and navigates to `#settings`; `OcrCard` attaches `id={OCR_SECTION_ID}` (`"settings-ocr"`) with `scroll-mt-6` and calls `takePendingOcrScroll()` on mount to scroll into view.
- **Tests:** Two pure-Node test suites exist — `node --test app/web/tests/*.test.mjs` (37 tests) and `node --test app/web/src/lib/*.test.ts` (27 tests covering `askTarget`, `dictationCore`, and `refKeys`). None require a DOM; all 64 must stay green.
- **Working tree note:** In the main checkout, `app/web/package.json`, `app/web/pnpm-lock.yaml`, and `app/web/vite.config.ts` currently have local uncommitted dev-only edits for `screensquire` (configured with `apply: "serve"`). Do **not** revert, modify, or stage those three files.

## Decisions (final)

1. **Dictation button and send button stay completely unchanged.** Keep every one of the following blocks verbatim (exact markup, variants, borders, sizing, disabled logic, shortcuts, and behavior):
   - In `AskChatView.tsx`:
     - The composer `<textarea>` `onKeyDown` handler (`Alt+M` dictation toggle and `Cmd/Ctrl+Enter` submit)
     - The dictation `Button` (`MicIcon`/`SquareIcon`/`Loader2Icon`, `aria-label="Dictate"` / `"Stop dictation"`)
     - The recording duration / silence-countdown timer `<span>`
     - The submit `Button` (`ArrowUpIcon`, `aria-label="Start research"`)
     - The `<p role="status" aria-live="polite">` dictation status paragraph
   - In `ChatThread.tsx`:
     - The follow-up `<form onSubmit={submitFollowUp}>` textarea `onKeyDown` (`Cmd/Ctrl+Enter`)
     - The follow-up submit `Button` (`ArrowUpIcon` / `Loader2Icon`, `aria-label="Send follow-up"`)
     - `submitFollowUp` and `useFollowUp` submission mechanics
2. **Scope of changes:**
   - Handwritten edits are strictly limited to `app/web/src/` and `app/web/tests/`.
   - `app/web/dist/` is an in-scope generated output: rebuild it once at the end via `pnpm --dir app/web build` on the feature branch and commit it alongside the source changes so `app/server.py` serves the updated UI.
   - No edits to `app/server.py`, `harness/`, `tests/`, `app/web/package.json`, `app/web/pnpm-lock.yaml`, or `app/web/vite.config.ts`. Zero new npm dependencies; zero third-party network requests.
3. **Preserve all existing deep links and privacy/review safety flows:**
   - Hash routes (`#ask`, `#settings`, `#scope=demo`, `#matter=<id>`, `#matter=<id>&overrides`, `#item=...&tab=memo|sent|reader:<id>&src=...&lines=...`) continue working identically.
   - All onboarding/install actions (Ollama model download progress in `SetupCard`, Savant key Add/Replace/Remove, OCR install + `OCR_SECTION_ID` scroll target, redaction review/approval/discard) remain accessible and functional.
   - Never fabricate unavailable data (e.g., no invented passage counts on `/api/runs` cards).
   - Never add model-written summaries or notes anywhere in the UI.

## Rollout & safety

- **Branch & worktree isolation:** Implement on a dedicated feature branch (e.g., `ui-cleanup`) in a separate git worktree so rebuilding `app/web/dist/` during development never alters the live main checkout served by `app/server.py`.
- **Worktree verification setup:** Because `.venv`, `node_modules`, `runs/`, `matters/`, and `.env` are git-ignored (and `app/server.py` / `harness/matters.py` resolve data folders relative to the checkout root), prepare the worktree for local verification as follows:
  1. Install web dependencies inside the worktree via `pnpm --dir app/web install --frozen-lockfile`.
  2. Start the server from the worktree on a non-default port using the main checkout's Python environment with `SUBQ_API_KEY` explicitly unset (and without copying `.env`), e.g. `env -u SUBQ_API_KEY <main-checkout>/.venv/bin/python app/server.py --port 8766`, so testing can never transmit data to Savant or incur API spend.
  3. Copy a small sample of public-law runs from `<main-checkout>/runs/` into the worktree's git-ignored `runs/` directory to test Recents and Research Thread views.
  4. For Matter Detail states, create throwaway matters in the worktree's git-ignored `matters/` folder from non-client fictional text (e.g., `samples/private/`) and hand-written `matter.json` fixtures covering `mapped`, `awaiting_review`, `failed`, and `paused` (with Savant clarifying questions) states.
- **Explicit staging:** Stage changes by explicit path (`git add app/web/src/... app/web/tests/... app/web/dist/...`) — never `git add -A` or `git add .` — so local uncommitted `screensquire` edits (if any exist in the checkout) are never committed.
- **Build hygiene check:** After `pnpm --dir app/web build`, verify that `app/web/dist/index.html` and all emitted assets under `app/web/dist/` contain zero references to `screensquire`.
- **Merge gate:** Merge `ui-cleanup` into the main branch only after human review of the diff and visual verification.
- **Rollback:** Revert the `ui-cleanup` merge commit on the main branch, which atomically restores both `app/web/src/` and the committed `app/web/dist/`.

## Design

### 1. Pure zero-import helpers (`app/web/src/lib/`)

Create four focused, zero-import helper modules (directly testable with `node --test`, matching `setupRows.ts` and `hash-route.ts`). Leave `app/web/src/lib/api.ts` (including `formatRunStamp`) unchanged.

1. **`app/web/src/lib/recents.ts`:**
   - `shortRunDate(run: string, timeZone?: string): string` — parses `YYYYMMDDTHHMMSSZ...` as UTC (`Date.UTC(...)`) and formats it in the browser's local time zone (or the optional `timeZone` parameter for deterministic tests) using `Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone }).formatToParts(date)`, extracting `month`, `day`, `hour`, and `minute` and joining them as `` `${month} ${day} · ${hour}:${minute}` `` (e.g. `"Dec 26 · 06:13"`, and `"Dec 26 · 00:05"` for midnight — never `"24:05"` or comma-separated). Falls back to `run` if unparseable.
   - `dedupeRecentItems<T extends { doc: string; question: string }>(items: T[], limit: number): T[]` — preserves chronological order (first occurrence wins, assuming `items` is newest-first as returned by `/api/runs`) and removes duplicate `doc + normalized question` entries (lowercased, collapsed whitespace), returning up to `limit` items. Used for the home-screen recent cards so re-running the same question does not fill all 3 slots with identical cards. (The sidebar Recents list keeps all runs so older runs remain reachable, disambiguated by matter + local timestamp.)
   - `makeDocNameResolver(matters: ReadonlyArray<{ id: string; name: string; docId?: string }>, shortNames: Record<string, string>): (doc: string | undefined) => string` — builds a lookup keyed by `m.docId ?? \`matter:${m.id}\`` across all matters (including archived client matters and public authorities). Returns `matter.name` if found, `"Client matter"` if `doc` starts with `"matter:"` (e.g., a deleted matter), `shortNames[doc] ?? doc` for public docs, or `"Document"` if empty.
   - `pickPendingQuestionsMatter<T extends { kind: string; archived?: boolean; mapStatus: string; questions?: unknown[] }>(selectedMatter: T | null, clientMatters: ReadonlyArray<T>): T | null` — returns the single matter to nudge about pending Savant questions using one unambiguous rule:
     - A matter is eligible iff `m.kind === "client_matter"`, `!m.archived`, `m.mapStatus !== "mapping"`, `m.mapStatus !== "sending"`, and `(m.questions?.length ?? 0) > 0`.
     - If `selectedMatter` is non-null: return `selectedMatter` if eligible, else `null` (never show an unrelated client's name while composing against a statute or another matter).
     - If `selectedMatter` is `null`: return the first eligible matter in `clientMatters` (already passed in `pinnedFirst` non-archived order), else `null`.

2. **`app/web/src/lib/spend.ts`:**
   - `computeSpendSummary(rows: ReadonlyArray<{ operation: string; costUsd: number }>)` — splits public-law mapping spend (`operation.toLowerCase().includes("public")`) vs. client-matter mapping spend (all other rows, fixing the bug where `.includes("map")` matched both), returning `{ total, publicSpend, publicCount, clientSpend, clientCount }`.

3. **`app/web/src/lib/inspector.ts`:**
   - `inspectorTab(view: "overview" | "memo" | "egress", activeReader: string | null): string | null` — returns `"memo"` for `"memo"`, `"sent"` for `"egress"`, and `activeReader ? \`reader:${activeReader}\` : null` for `"overview"`. Fixes the bug where clicking Details from Memo or Privacy on a local chat (`activeReader === null`) left `prev.tab` unchanged.
   - `formatMatterEgress(egress: { outbound_chars: number | null; mapped_at: string | null }, options?: { timeZone?: string }): string` — single shared formatter used in both the `Details` and `Privacy` inspector tabs so copy cannot drift and reflects only what the backend stores (`harness/matters.py` overwrites `outbound_chars` and `mapped_at` on each map, and individual files may be sent as is):
     - Both present: `"Latest approved send to Savant for this matter: <N> chars on <date>. This chat and its follow-ups sent 0 chars."`
     - Only `outbound_chars` present: `"Latest approved send to Savant for this matter: <N> chars. This chat and its follow-ups sent 0 chars."`
     - Only `mapped_at` present: `"Latest approved send to Savant for this matter on <date>. This chat and its follow-ups sent 0 chars."`
     - Neither present: `"This matter was mapped by Savant after your approval. This chat and its follow-ups sent 0 chars."`

4. **`app/web/src/lib/matterTabs.ts`:**
   - `pinMapPanel(matter: { kind: string; files: unknown[]; mapStatus: string }, mapping: boolean): boolean` — returns `true` iff `matter.kind === "client_matter" && matter.files.length > 0 && (mapping || matter.mapStatus !== "mapped")`.
   - `defaultMatterTab(matter: { files: unknown[]; mapStatus: string; questions?: unknown[]; intake?: { open: unknown[] } }, mapping: boolean): "questions" | "files" | "redaction" | "memos"` — returns `"files"` when `matter.files.length === 0 || mapping || matter.mapStatus === "awaiting_review" || matter.mapStatus === "failed"`; else `"questions"` when `(matter.questions?.length ?? 0) > 0 || (matter.intake?.open.length ?? 0) > 0`; else `"files"`.

### 2. Bug fixes & stale copy (`SettingsView.tsx`, `LaunchScreen.tsx`)

- **`SettingsView.tsx` Select labels:**
  - Add explicit `<SelectValue>` render functions on both `<Select>` controls (`#settings-local-model` and `#settings-ctx`):
    - Default local model: displays ``Recommended (${env?.default_model ?? "…"})`` when value is `RECOMMENDED`, else the selected model string.
    - Local context window: maps `"32768"` → `"32,768 tokens (low VRAM)"`, `"65536"` → `"65,536 tokens (recommended)"`, `"131072"` → `"131,072 tokens (16 GB+ memory)"`.
- **`SettingsView.tsx` Spend KPI bug & cleanup:**
  - Use `computeSpendSummary(SAMPLE_SPEND_LEDGER)` from `lib/spend.ts` so `Month-to-date` = `$5.49`, `Public law maps` = `$5.43` (`2 statutes mapped`), and `Client matter maps` = `$0.06` (`1 matter mapped`).
  - Remove the developer-facing paragraph referencing `app/web/BACKEND_TODO.md`.
  - Remove the duplicate `"Savant key saved"` / `"No Savant key"` badge from the Spend card header (key management lives in the `System & input` card).
  - Relabel the `"Preview data"` badge → `"Sample data"`.
  - Move `DictationRow` out of the Spend card into the `System & input` card.
- **Stale demo description copy (consistent across `LaunchScreen.tsx` and `SettingsView.tsx`):**
  - Replace the stale `"Three worked examples on public law..."` copy (demo now loads `demo/answers.json` only, per `App.tsx`'s `answersQuery`):
    - `LaunchScreen.tsx`: `"Eighteen public-law questions with each reader's answer, its grade, and the answer key. Read-only, and needs no setup."`
    - `SettingsView.tsx` (in the compact bottom Demo mode bar; see Section 8): `"Demo mode · Eighteen public-law questions with each reader's answer, its grade, and the answer key (read-only)."`

### 3. Sidebar & Matter Row (`ChatSidebar.tsx`, `MatterRow.tsx`, `App.tsx`)

- **Shared matter-name resolver (`App.tsx`):**
  - Build `resolveDocName = React.useMemo(() => makeDocNameResolver(allMatters, DOC_SHORT_NAMES), [allMatters])` in `App.tsx` (covering active client matters, archived client matters, and public authorities, with `"Client matter"` fallback for deleted `matter:<id>` handles) and pass `resolveDocName` to both `ChatSidebar` and `AskChatView`.
- **Sidebar footer (`ChatSidebar.tsx`):**
  - Replace `127.0.0.1 · Local` with `Ready · Local` when `localReady` is true, or `Local · Setup needed` when false. Keep the colored status dot and the rich tooltip (which continues to explain local-only execution and show the active model name).
- **Recents list (`ChatSidebar.tsx`):**
  - In workspace scope, render each recent item with a compact two-line layout (`py-1.5` instead of fixed `h-8`):
    - Line 1: truncated `chatTitle(it.question)` (`text-[13px]`)
    - Line 2: `<resolveDocName(it.doc)> · <shortRunDate(it.run)>` (`text-[11px] text-sidebar-foreground/55 truncate`)
  - In demo scope, keep the clean single-line example title (`it.title`).
- **Pending questions indicator (`MatterRow.tsx`):**
  - In `StatusDot`, when `asks > 0` and the matter is otherwise in the mapped/default branch (currently the tiny unlabeled green dot), render a compact numeric pill (`{asks}`, `min-w-4 px-1 text-[10px] font-mono leading-4 text-center rounded-full border border-egress-border bg-egress-subtle text-egress`) with the same `title` (`Savant has N question(s) for you`).
  - Keep the existing status dots for `needs_remap` (paused and unpaused), `mapping`, `awaiting_review`, `sending`, and `failed`.

### 4. New Research / Home (`AskChatView.tsx`, `ChatHeader.tsx`, `App.tsx`)

- **Dictation button & send button:** **Do not touch.** Keep the composer `<textarea>` `onKeyDown` (`Alt+M` and `Cmd/Ctrl+Enter`), the dictation `Button`, the recording timer `<span>`, the `ArrowUpIcon` submit `Button`, and the `<p role="status" aria-live="polite">` dictation status paragraph completely unchanged.
- **Composer context controls (`AskChatView.tsx`):**
  - Change the empty-state dropdown trigger label from `"Import case files"` (with `UploadIcon`) to `"Choose matter or statute"` (with muted `FolderIcon`), while keeping `selectedMatter.name` when selected.
  - When `!selectedMatter`, render a compact secondary `+ New matter` button right next to the dropdown trigger that calls `onOpenNewMatter(attachedFiles.length > 0 ? attachedFiles : undefined)` (so any ad-hoc attached files carry over into the dialog). Hide `+ New matter` when a matter is selected (where the clear `X` button sits) so the composer row never crowds the untouched dictation and send controls. Keep `Import case files…` and `New client matter…` available inside the dropdown menu.
- **Pending Savant questions nudge (`AskChatView.tsx`):**
  - Compute `pendingQuestionsMatter = pickPendingQuestionsMatter(selectedMatter, clientMatters)`.
  - When non-null and `onOpenMatter` is provided, show a compact single-line callout strip between the composer and the recent cards: `"<Matter name>: Savant has N clarifying question(s)."` + `"Review →"` button calling `onOpenMatter(pendingQuestionsMatter.id)`.
- **Deduplicated & enriched recent cards (`AskChatView.tsx`, `App.tsx`):**
  - In `App.tsx`, compute `sampleItems = React.useMemo(() => dedupeRecentItems(allItems, 3), [allItems])`.
  - In `AskChatView.tsx`, render each card with a top metadata line (`shortRunDate(it.run)`), the 2-line question text, and a bottom line with `resolveDocName(it.doc)` (with a `FolderIcon` for `isMatterDoc(it.doc)` or `BookOpenIcon` otherwise). No invented metrics.
- **Remove redundant bottom footer:** Delete the `"Runs locally on 127.0.0.1 · Your questions and memos never leave this computer"` `<p>` at the bottom of `AskChatView.tsx` (already stated in the subtitle and sidebar footer).
- **Header Demo shortcut (`ChatHeader.tsx`, `App.tsx`):**
  - Pass `scope`, `demoAvailable`, and `onViewDemo` to `ChatHeader`. On `activeView === "ask"` when `scope === "workspace"` and `demoAvailable` is true, render a subtle `"Demo examples"` ghost/outline button on the right side of `ChatHeader` that calls `onViewDemo`.

### 5. Research Thread & Inspector (`ChatThread.tsx`, `InspectorPanel.tsx`, `ChatHeader.tsx`, `App.tsx`)

- **Fix Details tab navigation (`App.tsx`):**
  - In `handleInspectorViewChange`, replace the inline ternary with `tab: inspectorTab(nextView, activeReader)` so switching back to `Details` (`"overview"`) from `Memo` or `Privacy` on a local chat clears `tab` to `null` instead of getting stuck on `prev.tab`.
- **Follow-up composer & send button (`ChatThread.tsx`):** **Keep the follow-up `<form onSubmit={submitFollowUp}>` textarea `onKeyDown`, submit `ArrowUpIcon` `Button`, and `submitFollowUp` / `useFollowUp` mechanics completely unchanged.**
- **Header (`ChatHeader.tsx`):**
  - On `activeView === "replay"` with `item`, render a breadcrumb: `[Icon] <itemDocName(item)> / <item.kind === "chat" ? "Research memo" : "Evaluation">`.
  - Shorten the single privacy pill and keep it accurate when `item.egress?.kind === "matter"` (so it never contradicts the matter map egress callout):
    - `sentTotal === 0 && item.egress?.kind === "matter"`: `"0 sent by this chat"` (tooltip: `"0 characters sent by this chat. Inspect matter map egress and what stayed local"`).
    - `sentTotal === 0` (public law): `"Local only · 0 sent"` (tooltip: `"Nothing left this computer. Inspect what stayed local"`).
    - `sentTotal > 0`: ``Memo sent (${memoPct}%)`` when `memoPct` is present, else `"Memo sent"`.
    - Keep its click action opening the `Privacy` (`sent`) inspector tab.
- **Thread stream (`ChatThread.tsx`):**
  - Remove the redundant document-name `<span>` (`{item.doc_title || docShortName(item.doc)}`) directly beneath the Turn 1 question bubble.
  - Shorten the collapsed inline trace button text so it stays accurate to the pipeline and never clips mid-sentence:
    - Local chat: `"Read <N> passages locally with <model> · quotes verified (<duration>)"` (with `LockIcon` + chevron).
    - Evaluation run: `"Read <N> passages locally with <model> (<duration>) · <M> chars sent to evaluation readers"`.
  - Fix step 1 of the expanded 3-step trace (`1. Mapped once by Savant`):
    - Make step 1 conditional on `isMatterDoc(item.doc)`:
      - Client matter: `"— ~<N> est. tok mapped by Savant (client matter)"` (or `"full matter"` when `estTokens` is null).
      - Public law: `"— ~<N> est. tok indexed for silent overrides & links (public law)"` (or `"full statute"` when `estTokens` is null).
    - Label estimated token counts as `~<N> est. tok` (matching the inspector).
  - For chat items (`isChat`), replace the muted `§ Research memo · <model> on this computer` banner with a clean header row showing `"Research memo"` (left) and compact actions on the right:
    - `Copy memo` button copying `plainLinks(item.memo)` (imported from `@/lib/copyText`, matching `InspectorPanel`'s memo copy button so pasted text has plain citations rather than raw in-app hash links).
    - `Explore overrides` outline button when `onOpenOverrides` is defined.
  - Remove the repeated `OverridesButton` both beneath the first memo **and** beneath each follow-up `research` answer (the top memo header row provides the single `Explore overrides` action without repeating it down the thread). Keep the bottom `Copy question + memo` button concise without the long `"for a second opinion in any chat app you choose"` helper text.
- **Inspector (`InspectorPanel.tsx`):**
  - Rename tab labels to **`Details`** (`view === "overview"`), **`Memo`** (`view === "memo"`), and **`Privacy`** (`view === "egress"`). Underlying URL hash values (`tab=memo`, `tab=sent`, or absent/`reader:<id>`) stay identical.
  - Adjust panel widths: `Details` slim (`w-[300px] xl:w-[320px]`), `Privacy` moderate (`w-[340px] xl:w-[380px]`), and `Memo` / `DocumentView` wide (`w-[440px] xl:w-[500px]`).
  - **`Details` tab cleanup:**
    - If `matterEgress` is present, render a prominent amber-bordered callout at the top:
      - Title: `Matter map egress`
      - Body: `formatMatterEgress(matterEgress)` (shared helper from `lib/inspector.ts`).
    - Keep the 3-step (or 4-step for evaluation runs) **Pipeline** section, labeling token counts as `~<N> est. tok` when estimated from `doc_chars / 4`.
    - **Remove the duplicate `Outputs` rows** for `memo.md` and `what-left-this-computer` (those are already top tabs). Only render the `Returned provisions` section when `returnedRefs.length > 0`.
    - **Merge `Privacy boundary` + `Environment`** into a clean **`Numbers`** key-value section:
      - `Source corpus`: `<N> chars`
      - `Verified memo`: `<N> chars (<pct>%)`
      - `Sent in this chat` (or `Sent to readers`): `<N> chars`
      - `Model`: `<formatModelName(item.model)>`
      - `Run`: `<formatRunStamp(item.run)>`
      - Keep the proportion bar only on non-local evaluation runs (`!local && item.doc_chars > 0`).
  - **`Privacy` (`egress`) tab cleanup:**
    - For `local && matterEgress`, lead with a clear amber-bordered `Matter map egress` block using `formatMatterEgress(matterEgress)` above the `Stayed on this computer` block (instead of burying it inside a bullet under `"Sent off this computer by this chat: nothing"`).
    - Omit the empty 4-column `Evaluation reader / Rd / Payload / Chars` table when `local && egressRows.length === 0`; show a concise single-line confirmation instead:
      - When `matterEgress` is present: `"0 characters sent by this chat."` (avoiding a `"nothing left this computer"` tail that would contradict the `Matter map egress` callout above it).
      - When `matterEgress` is absent (public-law chat): `"0 characters sent — nothing left this computer."`
    - Keep the full ledger table whenever `egressRows.length > 0` (evaluation runs).

### 6. Matter Detail View (`MatterDetailView.tsx`, `MapQuestions.tsx`, `ChatHeader.tsx`, `App.tsx`)

- **Full related memos list (`App.tsx` & `MatterDetailView.tsx`):**
  - Remove `.slice(0, 8)` from `relatedMatterItems` in `App.tsx` so the complete list is passed to `MatterDetailView`.
  - In the tabbed client-matter layout (`memos` tab), display the full `relatedItems` list and exact count on both the tab badge and the `"N threads · View all →"` row.
  - In the non-tabbed public-authority layout (`!isPrivate`), show the first 8 memos by default and render a `"Show all <N>"` button when `relatedItems.length > 8` so public authorities do not grow into an unbounded scroll.
- **Header (`ChatHeader.tsx`, `MatterDetailView.tsx`):**
  - `ChatHeader`: Show `Matters / <matter.name>` breadcrumb on `activeView === "matter"`.
  - `MatterDetailView` header:
    - Place the `h2` matter title on top, and a single concise metadata row underneath:
      - Private pill (`Private · Redacted locally`) or Public pill (`Public Authority`), followed by `· Mapped <when>` (when `mapStatus === "mapped"`), `· <tokens>` (preferring actual `matter.inputTokens` as `<N> tok`, else `~<estimatedTokens> est. tok`), `· <N> files`.
      - Retain **all** existing attention/status badges inline when applicable:
        - `needs_remap` + `paused` + open questions: `"Savant is waiting for your answers"`
        - `needs_remap` + `paused` + no open questions: `"Ready to continue mapping"`
        - `needs_remap` (unpaused): `"Changed — needs re-map"`
        - `mapping`: `"Redacting…"` / `"Sending to Savant…"`
        - `awaiting_review`: `"Needs fixing before it can be sent"` (when `review?.blocked`) or `"Waiting for your approval"`
        - `failed`: `"Mapping failed"`
        - `pending` (private): `"No files yet"`
    - Move `Delete matter` out of the top button bar into a `⋯` `DropdownMenu` rendered **only when `isPrivate`**, with:
      - An accessible icon-only trigger (`aria-label="Matter options"`).
      - `Export answers` (shown when `matter.intake?.canExport`, navigating to `exportAnswersUrl(matter.id)`).
      - `Delete matter…` (destructive variant, preserving `disabled={busy}`, opening the existing `DeleteMatterDialog` via `setConfirmDelete(true)`).
    - Reword the unaskable hint (`"Prepare the matter below, then approve the map to ask questions."`) to `"Prepare and approve the map to ask questions."` so it never relies on vertical position.
- **Tabbed workspace for client matters (`MatterDetailView.tsx`):**
  - Use `@/components/ui/tabs` (`TabsList variant="line"` with a subtle bottom border) with controlled `tab` state initialized from `defaultMatterTab(matter, mapping)` (resetting per matter via `key={viewingMatter.id}` in `App.tsx`).
  - **Preserve unsaved drafts (`keepMounted`):** Set `keepMounted` on **all four** `TabsContent` panels (`questions`, `files`, `redaction`, `memos`) so switching tabs never discards unsaved drafts in `IntakeForm`, `MapQuestions`, `RedactionListEditor`, or `KeptListEditor`.
  - **Surface unsaved redaction edits across tabs:**
    - Add an `onDirtyChange?: (dirty: boolean) => void` callback prop on `RedactionListEditor` (reporting its existing `dirty` boolean) and track `redactionDirty` in `MatterDetailView`.
    - Display a compact `"Unsaved"` badge/pill on the `Redaction rules` tab trigger whenever `redactionDirty` is true.
    - Pass `redactionDirty` and `onOpenRedaction={() => setTab("redaction")}` to `MapPanel`. While `redactionDirty` is true, render a short amber warning inside `MapPanel` next to the redact/approve actions (`"Unsaved changes in Redaction rules will not be applied until saved."` + an `"Open redaction rules"` button calling `onOpenRedaction`).
  - **Two independent rules above the tabs:**
    1. **Upload notices:** Whenever `isPrivate && notices.length > 0`, render the upload error alert above the tab bar.
    2. **Pinned `MapPanel`:** Render `MapPanel` above the tab bar iff `pinMapPanel(matter, mapping)` is true (`isPrivate && matter.files.length > 0 && (mapping || matter.mapStatus !== "mapped")`). Otherwise, when `isPrivate && matter.files.length > 0` (calm `mapped` state), render `MapPanel` inside the `Files` tab. When `matter.files.length === 0`, omit `MapPanel` (preserving the existing guard).
  - **Tab-aware copy & direct navigation in `MapPanel`:**
    - Reword `mapBlocked`'s intake message (`"Answer or skip the questions in About this matter first."`) to `"Answer or skip the opening questions in the Questions tab first."`
    - Reword `MapPanel`'s paused-questions message (`"Savant has read the matter and is waiting. Answer or skip its questions above to continue."`) to `"Savant has read the matter and is waiting. Answer or skip its questions in the Questions tab to continue."`
    - Remove the duplicate `blocked` `<p>` currently rendered twice inside `MapPanel`.
    - Pass `onOpenQuestions={() => setTab("questions")}` to `MapPanel` and show an `"Open questions"` button whenever `(matter.intake?.open.length ?? 0) > 0` or `(matter.paused && (matter.questions?.length ?? 0) > 0)` (when `!mapping && !awaiting && !failedWithReview`).
  - **4 tabs for client matters:**
    1. `questions` — **Questions** (count badge showing `(matter.questions?.length ?? 0) + (matter.intake?.open.length ?? 0)` when `> 0`): renders `MapQuestions` (when `!mapping && (matter.questions?.length ?? 0) > 0`), `IntakeForm`, and when `relatedItems.length > 0`, a slim jump row (`Recent memos in this matter · <N> thread(s) · View all →`) that switches to `memos`.
    2. `files` — **Files** (count badge `matter.files.length`): renders the Case files card (upload button, file list, OCR status, and `MapPanel` when `matter.files.length > 0 && !pinMapPanel(matter, mapping)`).
    3. `redaction` — **Redaction rules** (count badge `(matter.entities?.length ?? 0) + (matter.neverRedact?.length ?? 0) + (matter.exactRedactions?.length ?? 0)` when `> 0`, plus `"Unsaved"` badge when `redactionDirty`): renders `RedactionListEditor`, `KeptListEditor`, and `ExactListEditor`.
    4. `memos` — **Research memos** (count badge `relatedItems.length`): renders the full `relatedItems` list (with formatted local date from `shortRunDate(it.run)`), or a quiet empty state with a `"New research"` action when `matter.askable !== false`.
  - **Public authorities (`!isPrivate`):** Keep the clean non-tabbed layout (Included authority card + Research memos section capped at 8 with `"Show all <N>"`).
- **Tighter `MapQuestions.tsx`:**
  - Condense `CardDescription` from 4 sentences to 1–2 concise lines (still clearly stating that answers are redacted locally before Savant updates/continues the map, and whether Savant paused or the current map is usable).
  - When all options in a question are short (`const shortOptions = q.options.length >= 2 && q.options.every((o) => o.length <= 36)`), apply `className={shortOptions ? "sm:grid-cols-2" : undefined}` on `QuestionnaireChoices` and wrap `QuestionnaireInput` in `<div className={shortOptions ? "sm:col-span-2" : undefined}><QuestionnaireInput ... /></div>` (since `QuestionnaireInput` applies its `className` to the inner `<input>`, not its outer `questionnaire-input-wrapper` `div`).

### 7. Override Explorer (`OverrideExplorer.tsx`)

- **Compact header + stat strip:**
  - Place a compact horizontal stat strip right beside the `Override Explorer` title/subtitle (stacking cleanly on narrow screens):
    - `Entries` (`data.stats.entries`)
    - `Silent changes` (`data.stats.silent` of `data.stats.modifiers`)
    - `Quotes found` (`pct%`, `(<count>)`) — matching the filter toggle and card status wording
    - Only show `Map built by` if `data.model` is non-empty (no empty `–` card).
- **Themed sort Select:**
  - Replace the native `<select>` for `sort` with `@/components/ui/select` (`Select`, `SelectTrigger`, `SelectValue` with label render function mapping `"order"` → `"Sort: document order"` and `"kind"` → `"Sort: kind of change"`, `SelectContent`, `SelectItem`), keeping `aria-label="Sort"`.
- **Cleaner override cards:**
  - Move the kind badge (`Override` / `Condition` / `Limit` / `Delay`) and `Silent` badge (when `pair.silent`) next to `pair.topic` in the card header.
  - Keep accurate, consistent quote-status wording in the card header: `Quotes found` (with `CheckCircle2Icon` + `text-local`) vs. `Quote not confirmed` (with `AlertTriangleIcon` + `text-egress`), matching the `"Quotes found only"` filter toggle and stat strip.
  - Replace the wide middle column (`is changed by` + badge + arrow) with a slim centered `→` connector (`md:w-7`) between the two `ProvisionBox` cards, while keeping compact visible directional labels (`"Affected"` in the left box, `"Changed by"` in the right box) so sighted readers can immediately tell which provision prevails.
  - In the card footer row opposite `View quotes` / `Hide quotes`, retain `"Cites the rule it changes"` for non-silent pairs and `"Does not name the rule"` for silent pairs in subtle muted text (`text-[11px] text-muted-foreground`).

### 8. Settings Consolidation (`SettingsView.tsx`, `SetupCard.tsx`, `OcrCard.tsx`)

Consolidate Settings into a clear, resilient hierarchy (preserving every interactive capability and the `#settings-ocr` scroll anchor):

1. **System & input** card (first card, so `"Set up live research"` and `"Set up"` always land directly on setup):
   - Always render the card shell, the OCR row, and the Dictation row (never gated on `env` loading, so `/api/env` failure cannot hide OCR or `#settings-ocr`).
   - Conditionally render the `setupRows` list (`Ollama`, `Local model` with `usePull` download progress bar + `Download <model>` / `Also download <other>`, `Public-law documents`, and `Savant API key` + `SavantKeyEditor`) inside this card whenever `!inDemo && env` is present.
   - Keep **OCR** as its own dedicated component (`OcrRow` exported from `OcrCard.tsx`) preserving `id={OCR_SECTION_ID}`, `ref`, `scroll-mt-6`, `takePendingOcrScroll()` on mount, `On` / `Off` / `Not available` badge, concise 1-line description (`Scanned PDFs and images, read locally`), and `"Turn on OCR"` install flow + restart notice.
   - Move **Dictation** (`DictationRow`, or demo note when `inDemo`) here from the Savant spend card; shows `Ready (<model>)` / `Loading…` / `Turned off` / `Unavailable` badge and concise 1-line subtitle (`Transcribed locally; audio is not saved`).
   - Show a compact header badge (`Ready` / `Needs setup` when `!inDemo && env`) and the one-line `python3 install.py` hint only when `!ready`.
2. **Local reading model (Ollama)** card (second):
   - Default local model `<Select>` (with fixed label render function) + Local context window `<Select>` (with fixed label render function).
   - Keep the compact `Pre-send redaction verification · Always enforced` footer line (1 line).
3. **Savant mapping spend** card (third):
   - Fixed KPI split (`$5.49` Month-to-date, `$5.43` Public law maps, `$0.06` Client matter maps) using `computeSpendSummary`.
   - `"Sample data"` badge; remove duplicate `"Savant key saved"` badge, remove `DictationRow`, remove `BACKEND_TODO.md` note.
   - Keep the monthly spend cap input + progress bar + ledger table.
4. **Demo mode** compact dashed bar at the bottom (shown when `inDemo || env?.demo_available`):
   - `"Demo mode · Eighteen public-law questions with each reader's answer, its grade, and the answer key (read-only)."` + `"Open demo"` / `"Exit demo"` button.

### 9. Demo Examples (`DemoLanding.tsx`, `App.tsx`, `lib/types.ts`)

- Add an optional client-side field `grades?: { label: string; grade: "pass" | "partial" | "fail" | null }[]` to `RunItemSummary` in `app/web/src/lib/types.ts`, populated directly from `Object.values(q.readers)` when building `demoRuns` in `App.tsx` (keeping `summary` intact as well).
- In `DemoLanding.tsx`:
  - Add a lightweight statute filter pill row (`All` plus each distinct `doc` present in `items`, labeled via `docBadgeLabel(doc)`).
  - Render reader grades directly from `item.grades` as compact tinted status pills keeping both the reader label and grade word visible (so color is never the sole signal): `pass` (`border-local-border bg-local-subtle text-local`), `partial` (`border-egress-border bg-egress-subtle text-egress`), `fail` (`border-destructive/40 bg-destructive/10 text-destructive`), and neutral muted pill (`border-border bg-muted/50 text-muted-foreground`, displaying `—`) for `null` or unknown grades.

## Verification plan

1. **Pre-edit baseline checksums:**
   - Record `sha256sum app/web/package.json app/web/pnpm-lock.yaml app/web/vite.config.ts` in the active checkout before starting any edits.
2. **Unit tests (both test suites):**
   - Add `app/web/tests/recents.test.mjs` testing `shortRunDate` (explicit `00:xx` midnight hour formatting as `"Dec 26 · 00:05"` rather than `"24:05"`, a UTC timestamp crossing midnight in a non-UTC `timeZone`, separator `" · "`, and unparseable fallback), `dedupeRecentItems` (order preservation, whitespace/case normalization, cross-doc non-collision, limit), `makeDocNameResolver` (active matter, archived matter, deleted `matter:<id>` fallback to `"Client matter"`, public doc), and `pickPendingQuestionsMatter` (selected eligible, selected ineligible returns `null` even when another matter has questions, unselected picks first eligible, skips `mapping`/`sending`/archived).
   - Add `app/web/tests/spend.test.mjs` testing `computeSpendSummary` (public vs. client split, counts, empty list).
   - Add `app/web/tests/inspector.test.mjs` testing `inspectorTab` (chat with `activeReader: null` returning `null` for `"overview"`, evaluation with `activeReader: "sonnet"`, `"memo"`, `"egress"`) and `formatMatterEgress` (all four nullability combinations of `outbound_chars` and `mapped_at`).
   - Add `app/web/tests/matter-tabs.test.mjs` testing `pinMapPanel` and `defaultMatterTab` across every `MapStatus` (`pending`, `needs_remap`, `mapping`, `awaiting_review`, `sending`, `mapped`, `failed`), `paused: true/false`, `mapping: true/false`, zero files, open Savant questions, and open intake questions.
   - Run **both** test globs:
     - `node --test app/web/tests/*.test.mjs` (37 existing + all new tests pass)
     - `node --test app/web/src/lib/*.test.ts` (all 27 existing tests pass)
3. **Typecheck, production build & guard checks:**
   - Run `pnpm --dir app/web typecheck` and `pnpm --dir app/web build` — zero TypeScript or Vite errors.
   - Confirm `sha256sum app/web/package.json app/web/pnpm-lock.yaml app/web/vite.config.ts` matches the pre-edit baseline byte-for-byte.
   - Confirm `grep -ri screensquire app/web/dist/` returns no matches.
   - Inspect `git diff app/web/src/components/AskChatView.tsx app/web/src/components/ChatThread.tsx` specifically across the protected blocks (`AskChatView`: textarea `onKeyDown`, dictation `Button`, recording timer `<span>`, submit `ArrowUpIcon` `Button`, `<p role="status" aria-live="polite">`; `ChatThread`: follow-up form `onKeyDown`, submit `ArrowUpIcon` `Button`, `submitFollowUp`/`useFollowUp`) to confirm zero modifications.
4. **Manual / Playwright visual verification (in the worktree via `env -u SUBQ_API_KEY <main-checkout>/.venv/bin/python app/server.py --port 8766`, 1440×900 & ~1280×800, dark & light mode):**
   - **Launch screen:** shows `"Eighteen public-law questions with each reader's answer, its grade, and the answer key. Read-only, and needs no setup."`
   - **New Research:** dropdown says `"Choose matter or statute"`, `+ New matter` button appears when no matter is selected and forwards attached files if present, hides when a matter is selected; dictation & send buttons are untouched; pending-questions nudge obeys the selected-vs-unselected rule; recent cards are deduplicated with local date + matter name (no raw `matter:<id>`); `Demo examples` button in header works.
   - **Research Thread & Inspector:** header breadcrumb + concise privacy pill (`"0 sent by this chat"` for client-matter chats, `"Local only · 0 sent"` for public-law chats); accurate non-clipping inline trace (`Read <N> passages locally... · quotes verified`); step 1 trace text adapts for client matters vs. public law with `~<N> est. tok`; memo header `Copy memo` copies `plainLinks(item.memo)` and `Explore overrides` appears once in the header (not repeated under the first memo or follow-up research answers); inspector `Details`/`Memo`/`Privacy` tabs; clicking `Details → Memo → Details` and `Details → Privacy → Details` works on local chats; `Matter map egress` callout matches in both `Details` and `Privacy`, and the `Privacy` confirmation line says `"0 characters sent by this chat."` for matter chats (no contradictory `"nothing left this computer"` tail); no `memo.md`/`what-left-this-computer` output rows; follow-up send button untouched; citation click opens `DocumentView`.
   - **Matter Detail:** tabbed layout (`Questions`, `Files`, `Redaction rules`, `Research memos`) on client matters; `⋯` menu (`aria-label="Matter options"`) renders only on private matters with `Export answers` and `Delete matter…` (`disabled={busy}`); type an unsaved intake answer, a Savant question choice, a redaction name draft, and a kept-term draft, switch across all tabs and back, and confirm all four drafts survive (`keepMounted`); confirm the `"Unsaved"` marker on `Redaction rules` and the warning + link inside `MapPanel` appear while redaction edits are unsaved; verify `MapPanel` stays pinned above tabs in `needs_remap`/`mapping`/`awaiting_review`/`failed`/`paused` fixture states and shows `"Open questions"` when blocked by intake or paused Savant questions; verify `MapQuestions` renders 2×2 short options with full-width free-text input and working keyboard shortcuts/arrow navigation; confirm `Research memos` tab lists all client-matter memos while public authorities show 8 with a `"Show all <N>"` button.
   - **Override Explorer:** compact stat strip with no empty `–` card, themed sort `Select`, streamlined cards with visible `Affected` / `Changed by` cues and consistent `Quotes found` / `Quote not confirmed` terminology, quote expansion & source dialog still work.
   - **Settings:** `System & input` sits first (always rendering OCR + Dictation even if `/api/env` is unavailable); `Select` triggers display human-readable labels (never `__recommended__` or `65536`); `Client matter maps` shows `$0.06`; no `BACKEND_TODO.md` text; `#settings-ocr` scroll targets the OCR row; compact `Demo mode` bar sits at the bottom.
   - **Demo Examples:** statute filter pills filter cards; structured grade pills render label + grade word cleanly (including neutral `—` for null); clicking an example opens `DemoAnswerView`.
   - **DevTools Network & Console:** requests go to `127.0.0.1` only; zero console errors.
