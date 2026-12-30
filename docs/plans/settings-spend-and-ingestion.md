# Plan: persistent settings, Savant spend ledger, and complete legal document ingestion

## Context

Two high-leverage workflow gaps share the same core backend and frontend files (`app/server.py`, `harness/matters.py`, `app/web/src/App.tsx`, `app/web/src/lib/api.ts`, `app/web/src/lib/types.ts`, `app/web/src/lib/matters.ts`, `app/README.md`, `harness/README.md`, and `app/web/dist/`), so they are combined into one cohesive plan:

1. **Settings persistence, wired context window, and real Savant spend/budget ledger (`app/web/BACKEND_TODO.md` §6 — the only remaining open section):**
   - `app/web/src/components/SettingsView.tsx:57-79, 262-400` still displays hardcoded `SAMPLE_SPEND_LEDGER` rows (`$5.49`, badged `"Sample data"`) instead of real Savant mapping spend.
   - `SettingsView.tsx:320-360` edits `monthlyBudgetUsd` only in browser `localStorage` (`app/web/src/lib/settings.ts`), compares it against the fake `$5.49` total, and never checks or enforces it in `app/server.py` (`_post_approve` / `start_send_job`) before dispatching paid 4M-context Savant calls.
   - `SettingsView.tsx:204-238` offers a **Local context window** picker (`32,768` / `65,536` / `131,072`) that is saved only in `localStorage` and never sent to or read by the server; `app/server.py:452-453` (`_local_model`) hardcodes `65536`, so low-VRAM users lowering the window to `32,768` see no effect.
   - `localModel` is browser-`localStorage`-only, disconnected from `harness/config.py:199-206` (`local_model()`) and `harness/matters.py:54-58` (`names_model_name_default()`), so picking a model in Settings does not propagate to redaction or persist across browsers.
   - `harness/matters.py:2330-2460` (`run_send`) receives the full Responses API `usage` object from `bm.call_savant()`, but stores only `input_tokens` on the final map—discarding output/reasoning/cached tokens, dropping usage on pause-to-ask turns, and overwriting prior spend on re-maps. `harness/build_map.py:623-658` (`call_json`) and `harness/build_terms.py:149` also make paid Savant calls whose cached/reasoning tokens are discarded and never recorded in a spend ledger.

2. **Real-world legal document ingestion and file management:**
   - `harness/matters.py:696-724` (`extract_text` for `.docx`) iterates only `word/document.xml` `<w:t>` nodes: it silently drops **footnotes** (`word/footnotes.xml`), **endnotes** (`word/endnotes.xml`), **comments** (`word/comments.xml`), and **headers/footers**, collapses Word tables without column delimiters, duplicates or misses text inside wrapper elements (`w:sdt`, `w:txbxContent`, `mc:AlternateContent`), silently merges unaccepted tracked insertions (`<w:ins>`) and moved-from text (`<w:moveFrom>`) while dropping deletions (`<w:delText>`) with no warning, and gives no warning when automatic Word numbering (`<w:numPr>`, directly or via `word/styles.xml`) is omitted.
   - Existing `.docx` files already stored in a matter cannot be re-extracted with the improved parser; even removing and re-adding the same `.docx` file would collide with `matter_hash` (`harness/matters.py:1475-1493`), causing `run_prepare` to skip mapping with `"Nothing changed since the last map; Savant was not called."`
   - `harness/matters.py:63` (`TEXT_EXTENSIONS`) excludes emails (`.eml`) and spreadsheets (`.csv`, `.xlsx`)—even though `infer_category` checks for `"email"` in filenames (`matters.py:619`) and `route_by_type.py:30` uses *"Summarize the emails about the refund"* as a canonical prompt.
   - `app/server.py:1410-1414` (`_patch_file`) only accepts `{"skipRedaction"}`, so users cannot fix a misclassified file category after upload—even though `Statute / Regulation` triggers dedicated statutory section splitting (`app/README.md:46-48`) and `matter_hash()` already includes `f["category"]`.
   - `app/web/src/components/MatterDetailView.tsx:494-566` offers no way to preview or search a file's extracted text inside the Files tab before preparing/mapping or asking questions.

## Goal

- **Persist settings on disk** (`settings.json`, git-ignored) via `GET`/`PATCH /api/settings`, wiring `localModel` into local research, follow-ups, redaction, and OCR checks, and wiring `contextWindow` as the server-authoritative context size for local research and follow-ups (while redaction and OCR checks stay at their fixed `8,192` window), with safe one-time migration from legacy browser `localStorage`.
- **Track real Savant mapping spend** in an append-only local ledger (`runs/usage.jsonl`, PII-free) using **SubQ Savant 1.5 standard list pricing** (`$0.10` / 1M input, `$0.50` / 1M output including reasoning, `$0.01` / 1M cached input, overridable by env vars, keeping `bm.MODEL` unchanged), exposed via `GET /api/usage`. Replace `SAMPLE_SPEND_LEDGER` in `SettingsView.tsx` with real month-to-date KPIs, per-matter breakdown, sub-cent USD formatting, blur/Enter-committed monthly budget cap editing, and recent call history, and enforce configurable soft/hard monthly budget caps (`budgetEnforcement: "warn" | "block"`) with deadlock-free concurrent in-flight reservation tracking and pre-send cost estimates in `ReviewDialog.tsx` and `POST /api/matters/<id>/approve`.
- **Upgrade `.docx` extraction and add stdlib-only `.eml`, `.csv`, and `.xlsx` ingestion:** extract `.docx` tables, nested tables, wrappers (`w:sdt`, `w:hyperlink`, `w:smartTag`, `w:txbxContent`, single-branch `mc:AlternateContent`), sequentially numbered footnotes, endnotes, and comments, substantive headers/footers, unaccepted tracked changes/moves warnings, direct and style-inherited automatic numbering warnings, and a **"Read again"** re-extraction path for older `.docx` files; extract `.eml` with per-`multipart/alternative` plain-vs-HTML resolution and without descending into attachments or attached `message/rfc822` emails; extract `.csv` safely; extract `.xlsx` with range-checked Excel date, time-of-day, and elapsed-duration rendering (`xl/styles.xml` + `date1904`) and labeled/warned hidden sheets, rows, and columns; refuse `.msg` with helpful guidance; support **editable file categories** (with mapped-matter confirmation) and **windowed/searchable extracted-text file preview** matching `/api/document` line numbering.
- **Zero new dependencies:** Python standard library only (`zipfile`, `xml.etree.ElementTree`, `email`, `csv`, `json`, `datetime`, `fcntl`/`msvcrt`, etc.) and zero new npm packages.

## Facts about the code this plan relies on (verify first)

1. **Dependencies & untouched files:**
   - `requirements.txt:1-2` contains only `openai==3.68.0` and `pypdf==7.3.1`.
   - `app/web/package.json`, `app/web/pnpm-lock.yaml`, and `app/web/vite.config.ts` have local uncommitted `screensquire` dev edits and MUST NOT be modified.
   - `tests/test_public_docs.py:23` rejects any `/home/<user>/` path in tracked files.
2. **Server & config (`app/server.py`, `harness/config.py`, `harness/matters.py`, `harness/build_map.py`, `harness/build_terms.py`):**
   - `app/server.py:79` defines `_SAFE = re.compile(r"^[A-Za-z0-9._:\-]+$")`.
   - `app/server.py:452-453` defines `def _local_model(model_name: str) -> rb.Model: return rb.Model(model_name, config.ollama_host(), 65536, show_fn=rl.ollama_show)` and calls it in `start_job` (`server.py:530`) and `start_followup` (`server.py:604`).
   - `app/server.py:943-975` defines `start_map_job` (which currently passes `NAMES_MODEL_FACTORY or matters.ollama_names_model` without pinning the resolved model name) and `start_send_job` (which calls `matters.begin_send` and `_savant_client()`).
   - `harness/config.py:96-166` implements `_file_lock(path)` (cross-platform `fcntl`/`msvcrt`, opening `Path(str(path) + ".lock")` directly in `path.parent`) and atomic mode-`0600` writes with `fsync` + `os.replace`. `config.local_model()` (`config.py:199-206`) reads `LOCALMEMO_MODEL`, else `recommendation().get("model")`, else `FALLBACK_MODEL`.
   - `harness/matters.py:54-58` (`names_model_name_default()`) returns `SAVANT_NAMES_MODEL` else `config.local_model()`. `matters.ollama_names_model` (`matters.py:1828`) and `_default_check_model` (`matters.py:1007`) both construct `rb.Model` with a fixed `8192` context window.
   - `harness/matters.py:51` defines `MAX_DOCX_XML_BYTES = 20 * 1024 * 1024` (referenced by `tests/test_matters.py:109`).
   - `harness/matters.py:1475-1493` (`matter_hash`) hashes `[f["sha256"], f["category"]]` plus optional keys (`skip`, `never`, `edited` from `f["text_sha256"]`, `exact`) only when present; `_drop_review` (`matters.py:1887-1893`) deletes any staged review and sets `map_status = "needs_remap" if m.get("files") else "pending"`. `PIPELINE_VERSION = 6` (`matters.py:46`).
   - `harness/matters.py:2090-2142` (`_continuation`, `_assemble_preparation`) computes continuation size `len(text) + sum(len(json.dumps(x, ensure_ascii=False)) for x in turn["items"])` and writes `continue.txt` / `continue_chars`.
   - `harness/matters.py:2330-2460` (`run_send`) calls `bm.call_savant(...)` returning `(raw, status, usage)`. `bm.call_savant` can be invoked once (`whole` or continuation) or twice (fallback retry on continuation 400/404/413/422), and may pause on `bm.parse_questions(raw)` (`matters.py:2388-2402`) before writing `map.json`.
   - `harness/build_map.py:30` sets `MODEL = "subq-savant-1.4"`; `call_json` (`build_map.py:623-658`) calls `call_savant` and updates `stats["input_tokens"]` and `stats["output_tokens"]`. `harness/build_terms.py:139, 149` initializes `stats = {"input_tokens": 0, "output_tokens": 0}` and calls `bm.call_json(...)`; `harness/map_private_test.py:127` calls `bm.call_savant(...)` for developer benchmarking.
   - `harness/run_branches.py:187` (`self.line_starts = [0] + [m.end() for m in re.finditer("\n", text)]`), `harness/matters.py:1735`, and `harness/matters.py:2769` all count lines strictly by `"\n"` (not `splitlines()`).
   - `app/server.py:1410-1414` (`_patch_file`) currently checks `if set(body) != {"skipRedaction"}: raise ...`. `tests/test_redaction_control.py:509-514` asserts `PATCH /api/matters/<id>/files/<fid>` with `{"skipRedaction": "x"}` returns `400`, `{"skipRedaction": True, "x": 1}` returns `400`, unknown file id returns `404`, and `{"skipRedaction": True}` returns `200`.
3. **Test harnesses (`tests/`):**
   - `tests/test_matters.py:70-85` (`Base.setUp`/`tearDown`), `tests/test_matter_ask.py:67-86` (`Store.setUp`/`tearDown`), `tests/test_continue_map.py:45`, and `tests/test_redaction_control.py:32` reach `begin_send`/`run_send` and HTTP routes while redirecting only `matters.MATTERS_DIR`. `tests/test_setup.py:129-138` (`test_local_model_order`) calls `config.local_model()` directly.
4. **Frontend (`app/web/src/`):**
   - `app/web/src/lib/settings.ts:1-84` stores `LocalSettings` (`localModel`, `localModelExplicit`, `contextWindow`, `monthlyBudgetUsd`, `strictRedactionCheck`) in `localStorage` under `"localmemo-settings-v2"`. `strictRedactionCheck` is unread outside `settings.ts`.
   - `app/web/src/lib/spend.ts:1-17` exports `computeSpendSummary` (tested by `app/web/tests/spend.test.mjs`).
   - `app/web/src/components/SettingsView.tsx` renders `SetupCard`, Local reading model card, and Savant mapping spend card (currently using `SAMPLE_SPEND_LEDGER`).
   - `app/web/src/components/ReviewDialog.tsx:1512-1573` renders the approval footer; `approveMatter` in `app/web/src/lib/matters.ts:677-700` posts `{ reviewId }` to `/api/matters/<id>/approve`.
   - `app/web/src/lib/matters.ts:21-29` defines `CATEGORIES` (including `"Client's Statement of Facts"` for intake) and `ACCEPTED_FILES`.
   - `app/web/src/components/MatterDetailView.tsx:494-566` renders each uploaded file row with redaction dropdown (`Redact` / `Send as is`) and remove button.

If any described behavior or named symbol differs in the working tree (ignoring harmless line-number shifts), stop and report before editing.

## Rollout

- **Branch:** Work on `feat/settings-spend-and-ingestion` (already branched from `main`). Never commit to `main`.
- **Unmodified files:** Do not modify `app/web/package.json`, `app/web/pnpm-lock.yaml`, or `app/web/vite.config.ts`.
- **Dependencies:** Zero new Python or npm dependencies.
- **Gitignore:** Add `settings.json` and `settings.json.lock` to `.gitignore` (`runs/` is already git-ignored).
- **Build artifact:** Rebuild `app/web/dist/` (`pnpm --dir app/web run build`) after frontend changes pass typecheck and unit tests.

## Design

### Part 1: Disk-Persisted Settings (`harness/settings_store.py`, new + `harness/config.py` + `app/server.py`)

Create a stdlib-only module `harness/settings_store.py`:

- **Storage path & call-time resolution:**
  - `SETTINGS_PATH = ROOT / "settings.json"` (monkeypatchable in tests).
  - Every public function accepts `path: Path | None = None` and resolves `target = SETTINGS_PATH if path is None else Path(path)` **at call time** (never binding `SETTINGS_PATH` as a default parameter value at definition time).
- **Constants & schema:**
  - `ALLOWED_CONTEXT_WINDOWS = (32768, 65536, 131072)`
  - `ALLOWED_BUDGET_ENFORCEMENT = ("warn", "block")`
  - `MAX_MONTHLY_BUDGET_USD = 100_000.0`
  - `DEFAULTS = {"localModel": "", "contextWindow": 65536, "monthlyBudgetUsd": 50.0, "budgetEnforcement": "warn"}`
  - `_SAFE_MODEL = re.compile(r"^[A-Za-z0-9._:\-]+$")` (matching `app/server.py:79`; rejects `.` and `..`).
- **Validation (`validate_patch(patch: dict) -> dict`):**
  - Rejects non-dict or any key outside `set(DEFAULTS)` with `SettingsError` (mapped to HTTP 400).
  - `localModel`: must be `str`; stripped; either `""` (follow server default/recommendation) or match `_SAFE_MODEL` and `not in (".", "..")` and `len <= 120`.
  - `contextWindow`: must be `int` (and `not isinstance(v, bool)`) and in `ALLOWED_CONTEXT_WINDOWS`.
  - `monthlyBudgetUsd`: must be `int | float` (and `not isinstance(v, bool)`), finite (`math.isfinite`), `0 <= v <= MAX_MONTHLY_BUDGET_USD`, rounded to 2 decimal places (`0` disables monthly budget alerts/blocks).
  - `budgetEnforcement`: must be in `ALLOWED_BUDGET_ENFORCEMENT` (`"warn"` or `"block"`).
- **Load & Save (`load(path=None) -> dict`, `load_with_meta(path=None) -> tuple[dict, bool]`, `update(patch: dict, path=None) -> dict`):**
  - `update(patch)` acquires the thread lock, calls `target.parent.mkdir(parents=True, exist_ok=True)` **before** entering `config._file_lock(target)`, reads current disk state, merges the validated patch, writes an atomic temp file with mode `0o600` + `fsync` + `os.replace`, and returns the full settings dict.
  - `load_with_meta()` returns `(merged_settings, persisted_on_disk)`. If `settings.json` does not exist, returns `(dict(DEFAULTS), False)`. If a field on disk is invalid/corrupted, falls back safely to that field's default rather than crashing startup.
- **No circular imports (`harness/config.py` ↔ `harness/settings_store.py`):**
  - `harness/settings_store.py` imports `config` (using `config._file_lock` and `config.ROOT`).
  - `harness/config.py` imports `settings_store` **lazily inside `local_model()` and `context_window()`** (never at top level), so `config.py` remains standalone for `install.py` and never introduces a circular import.
- **Wiring across Python:**
  - `harness/config.py`:
    - Add `server_default_model() -> str`: returns `os.environ.get("LOCALMEMO_MODEL")`, else `recommendation().get("model")`, else `FALLBACK_MODEL`.
    - Update `local_model() -> str` precedence to match `app/README.md:14`:
      1. `settings_store.load()["localModel"]` if non-empty (wrapped defensively so `install.py` works even before anything else),
      2. `server_default_model()`.
    - Add `context_window() -> int`: returns `settings_store.load()["contextWindow"]` (always in `ALLOWED_CONTEXT_WINDOWS`, default `65536`).
    - Because `harness/matters.py:54-58` (`names_model_name_default()`) calls `config.local_model()` when `SAVANT_NAMES_MODEL` is unset, changing `localModel` in Settings automatically applies to local research, follow-ups, redaction, and OCR checks (`_default_check_model`).
    - **Context window scope:** `contextWindow` applies ONLY to local research (`start_job`) and follow-ups (`start_followup`). Redaction (`matters.ollama_names_model` at `matters.py:1828`) and OCR checks (`matters._default_check_model` at `matters.py:1007`) keep their fixed `8,192` token window.
  - `app/server.py`:
    - Update `_local_model(model_name: str) -> rb.Model` to pass `config.context_window()` (instead of hardcoded `65536`) to `rb.Model(...)`.
    - **Server as single source of truth for `contextWindow`:** do **NOT** add `contextWindow` to `POST /api/ask` or `start_job`; both `start_job` and `start_followup` read the persisted `config.context_window()` via `_local_model(model_name)`, preventing a slow initial `GET /api/settings` in the browser from accidentally overriding a saved `32768` window with the `65536` default.
    - **Pin redaction model name in `start_map_job` (`app/server.py:943-956`):** resolve `model_name = matters.names_model_name_default()` once at job start, build `factory = NAMES_MODEL_FACTORY or (lambda name=model_name: matters.ollama_names_model(name))`, and pass both `factory` and `names_model_name=model_name` into `matters.run_prepare(...)`. This eliminates any race if `PATCH /api/settings` changes `localModel` while preparation is running.
    - In `environment()`: keep `"default_model": config.server_default_model()` (so the Settings dropdown's `"Recommended (server default: …)"` label stays accurate when the user picks an explicit override) and add `"context_window": config.context_window()`.
    - Add workspace-only endpoints (never under `/api/demo/*`, guarded by `_host_ok`/`_origin_ok`):
      - `GET /api/settings` → `{ ...settings, persisted: bool }`
      - `PATCH /api/settings` → validates non-empty patch via `settings_store.update(body)` and returns `{ ...settings, persisted: True }` (400 on invalid/unknown keys or empty object).

### Part 2: Savant API Usage & Spend Ledger (`harness/usage_ledger.py`, new + `harness/matters.py` + `harness/build_map.py` + `harness/build_terms.py` + `app/server.py`)

Create a stdlib-only module `harness/usage_ledger.py`:

- **Storage path & call-time resolution:**
  - `LEDGER_PATH = ROOT / "runs" / "usage.jsonl"` (monkeypatchable in tests; `runs/` is already git-ignored).
  - Every function accepts `path: Path | None = None` / `ledger_path: Path | None = None` and resolves `LEDGER_PATH` **at call time** (never bound at function definition time).
- **Pricing rates (`pricing_rates() -> dict`):**
  - Default estimated USD per 1M tokens — **SubQ Savant 1.5 published standard list pricing** (leaving `bm.MODEL = "subq-savant-1.4"` unchanged):
    - `DEFAULT_INPUT_USD_PER_M = 0.10`
    - `DEFAULT_OUTPUT_USD_PER_M = 0.50` (including reasoning tokens)
    - `DEFAULT_CACHED_INPUT_USD_PER_M = 0.01`
  - Overridable via environment variables `SAVANT_INPUT_USD_PER_M`, `SAVANT_OUTPUT_USD_PER_M`, `SAVANT_CACHED_INPUT_USD_PER_M` (parsed safely as non-negative finite floats, falling back to defaults if unset or invalid).
  - `estimate_cost_usd(input_tokens: int, output_tokens: int = 0, cached_tokens: int = 0, rates: dict | None = None) -> float`:
    - OpenAI/SubQ Responses API counts `cached_tokens` as a subset of `input_tokens`, and `reasoning_tokens` as a subset of `output_tokens`.
    - `uncached_input = max(0, input_tokens - min(input_tokens, cached_tokens))`
    - `cached = min(input_tokens, max(0, cached_tokens))`
    - `cost = (uncached_input * r["inputPerMillion"] + cached * r["cachedInputPerMillion"] + max(0, output_tokens) * r["outputPerMillion"]) / 1_000_000`
    - Returns `round(cost, 6)`.
- **Usage extraction (`extract_usage(usage) -> dict`):**
  - Accepts a dict, SDK object, or `None`.
  - Extracts `input_tokens`, `output_tokens`, `cached_tokens` (from `input_tokens_details.cached_tokens`), `reasoning_tokens` (from `output_tokens_details.reasoning_tokens`) as non-negative ints (`0` when absent or non-numeric), plus `has_usage: bool`.
- **Ledger record format (strictly PII-free):**
  - Never stores document text, prompts, filenames, or client matter names—only IDs and numeric telemetry:
    ```json
    {
      "ts": "2026-12-30T01:30:00+00:00",
      "kind": "client",
      "operation": "client_map",
      "target_id": "m-abcdef123456",
      "model": "subq-savant-1.4",
      "input_tokens": 42310,
      "output_tokens": 4120,
      "cached_tokens": 0,
      "reasoning_tokens": 1850,
      "outbound_chars": 135392,
      "estimated_cost_usd": 0.006291,
      "estimated_tokens_only": false,
      "rates": {"inputPerMillion": 0.10, "outputPerMillion": 0.50, "cachedInputPerMillion": 0.01}
    }
    ```
  - `record(...)`: acquires the ledger thread lock, calls `target.parent.mkdir(parents=True, exist_ok=True)` **first** (so a fresh clone without `runs/` succeeds when opening `runs/usage.jsonl.lock`), **then** enters `with config._file_lock(target):`, opens `target` in `"a"` mode, writes one JSON line + `\n`, flushes, and calls `os.fsync`.
  - `read_entries(path=None) -> list[dict]`: parses line by line, skipping blank or malformed lines without raising (returns `[]` if missing).
  - `summarize(entries, month: str | None = None, resolve_name: Callable[[str, str], str] | None = None) -> dict`:
    - `month` defaults to current UTC `"YYYY-MM"` (validated `^\d{4}-(0[1-9]|1[0-2])$`, else 400).
    - Filters `mtd` entries where `ts.startswith(month + "-")`.
    - Computes `mtd`: `{ totalUsd, publicUsd, publicCount, clientUsd, clientCount, inputTokens, outputTokens, cachedTokens, reasoningTokens, calls }`.
    - Computes `allTime`: `{ totalUsd, calls }`.
    - Computes `byMatter`: aggregated per `(kind, target_id)` for `month`, sorted by `costUsd` descending, with `name` resolved live via `resolve_name(kind, target_id)` (never cached in the ledger; deleted matters display `"Deleted matter"`).
    - Returns `entries`: newest-first (capped at 100), each with live `targetName` and human-readable `operationLabel` (`"Client matter map"`, `"Client matter (clarifying questions)"`, `"Client matter (resumed map)"`, `"Public authority map"`, `"Public authority vocabulary"`, `"Public authority situations"`).
    - Also includes `rates: pricing_rates()`.
- **Global budget lock & in-flight reservations (`_check_budget_unlocked`, `check_budget`, `reserve_budget`, `release_budget`):**
  - Maintain a process-wide `_budget_lock = threading.Lock()` and `_inflight: dict[str, float] = {}` (mapping `reservation_id` / `job_id` → reserved input-estimate USD) plus `clear_reservations()` for test teardown.
  - Define an internal `_check_budget_unlocked(estimated_input_tokens: int, *, settings=None, ledger_path=None, now_month=None, include_inflight: bool = True) -> dict` that **assumes `_budget_lock` is already held** (never acquires `_budget_lock`):
    - Computes `estimatedUsd = estimate_cost_usd(estimated_input_tokens, 0, 0)` (input-only estimate before sending; output/reasoning tokens cannot be known ahead of time).
    - Reads current UTC month `mtdUsd` from `read_entries(ledger_path)` and sums `inFlightUsd = round(sum(_inflight.values()), 6)` when `include_inflight=True` (else `0.0`).
    - `budgetUsd = float(settings["monthlyBudgetUsd"])`, `enforcement = settings["budgetEnforcement"]`.
    - `projectedUsd = round(mtdUsd + inFlightUsd + estimatedUsd, 6)`.
    - `exceeded = budgetUsd > 0 and projectedUsd > budgetUsd`.
    - Returns `{ budgetUsd, enforcement, mtdUsd, inFlightUsd, estimatedUsd, projectedUsd, exceeded }`.
  - Public `check_budget(...)`: acquires `_budget_lock` once and delegates to `_check_budget_unlocked(...)`.
  - Public `reserve_budget(reservation_id: str, estimated_input_tokens: int, *, confirm_budget: bool = False, settings=None, ledger_path=None, now_month=None) -> tuple[bool, dict]`:
    - Acquires `_budget_lock` once and calls `_check_budget_unlocked(..., include_inflight=True)` directly (never calling the locking `check_budget`, avoiding self-deadlock!).
    - If `exceeded` and (`enforcement == "block"` or (`enforcement == "warn"` and not `confirm_budget`)): returns `(False, info)` without adding a reservation.
    - Otherwise stores `_inflight[reservation_id] = info["estimatedUsd"]` and returns `(True, info)`.
  - Public `release_budget(reservation_id: str) -> None`: acquires `_budget_lock` and pops `reservation_id` (idempotent).
- **Pre-send token/cost estimate for full and resumed sends (`harness/matters.py`):**
  - In `_assemble_preparation(...)`:
    - Compute `estimated_send_tokens`: for a full prompt, `est = math.ceil(len(prompt) / CHARS_PER_TOKEN)`; when a continuation exists (`more_facts is not None`), compute `cont_chars = len(more_facts) + sum(len(json.dumps(x, ensure_ascii=False)) for x in turn["items"])` (matching `_continuation`) and set `estimated_send_tokens = math.ceil(cont_chars / CHARS_PER_TOKEN)`.
    - Store `"estimated_send_tokens": estimated_send_tokens` in `review.json`.
  - In `_review_summary(mid)`:
    - Use `send_tokens = rev.get("estimated_send_tokens") or rev.get("estimated_tokens") or 0`.
    - Include `"estimatedSendTokens": send_tokens` and `"estimatedCostUsd": usage_ledger.estimate_cost_usd(send_tokens)` (full 6-decimal precision so the UI can format sub-cent figures accurately).
- **Hooking Savant calls:**
  - `harness/matters.py` `begin_send(mid, job_id, review_id, *, confirm_budget: bool = False)`:
    - Under `lock(mid)`, after validating `review_id`, `matter_hash`, `_blocked`, and `_prompt_ok`, read `send_tokens = rev.get("estimated_send_tokens") or rev.get("estimated_tokens") or 0` and call `allowed, budget_info = usage_ledger.reserve_budget(job_id, send_tokens, confirm_budget=confirm_budget)`.
    - If `not allowed`: raise `MatterError(409, "budget_exceeded", code="budget_exceeded", **budget_info)` **before** setting `map_status = "sending"` (so the staged review stays completely intact!).
    - If saving `map_status = "sending"` raises, release `job_id` in `except` before re-raising.
    - Attach `rev["_reservation_id"] = job_id` (in-memory only, never written to `review.json`) so `run_send` can release it.
  - `harness/matters.py` `run_send(...)`:
    - Record a ledger entry immediately after **every** completed `bm.call_savant()` call—before branching on `parse_questions(raw)` or `parse_slice_response(raw)`—so pause-to-ask turns, resumed turns, continuation fallback retries, and unparseable-JSON replies that consumed tokens are all logged.
    - Operation name: `"client_questions"` if `bm.parse_questions(raw)` is not None, else `"client_resume"` if `go_on` succeeded, else `"client_map"`.
    - If a Savant response omits `usage`, fall back to `math.ceil(size / CHARS_PER_TOKEN)` with `estimated_tokens_only: True`.
    - **Fail-safe logging:** wrap `extract_usage`, `estimate_cost_usd`, and `usage_ledger.record(...)` together in `try / except Exception as exc:` and emit `emit("log", text=f"Spend was not recorded ({type(exc).__name__}); mapping continues.")`, so an unexpected usage shape or disk glitch NEVER marks a paid map as failed or discards it.
    - Release `rev.get("_reservation_id")` immediately after recording the ledger row (preventing double-counting against `mtdUsd` while the rest of `run_send` finishes indexing) AND idempotently in `run_send`'s `finally:` block.
  - `app/server.py` `start_send_job(...)`:
    - Release `usage_ledger.release_budget(job_id)` in `work()`'s `finally:` block as well, guaranteeing the reservation is freed even if `_savant_client()` fails before `run_send` begins.
  - `harness/build_map.py` & `harness/build_terms.py` (CLI public-law mapping & vocabulary):
    - Give `bm.call_json(...)` an optional `on_usage: Callable[[Any, int], None] | None = None` callback invoked after each completed `call_savant(...)` call (including retries and parse failures), passing `(usage, len(sent_prompt))`.
    - Inside `bm.call_json(...)`, extract token counts safely via `usage_ledger.extract_usage(usage)` and update `stats` under the existing `lock` using `stats[key] = stats.get(key, 0) + val` for `input_tokens`, `output_tokens`, `cached_tokens`, and `reasoning_tokens` (so callers like `build_terms.py:139` that initialize `stats` with only `input_tokens` and `output_tokens` never hit `KeyError`).
    - Thread `on_usage` through `bm.run_slice_calls(...)` and `build_map.main(...)` to record each completed outline/slice call as it happens (`kind="public"`, `operation="public_map"`, `target_id=args.doc_id`), wrapped in `except Exception` so a ledger write error never aborts a build.
    - Pass `on_usage` in `build_terms.main(...)` (`kind="public"`, `operation="public_terms"` or `"public_situations"`, `target_id=args.doc_id`), likewise fail-safe.
    - **Policy for CLI scripts:** `build_map.py` and `build_terms.py` record spend only and do **not** enforce the web app's interactive monthly cap. `harness/map_private_test.py` (developer redaction benchmark over `samples/private/`) is **deliberately excluded** from `runs/usage.jsonl` so benchmark runs do not pollute user workspace spend.
  - `app/server.py` endpoints:
    - `GET /api/usage[?month=YYYY-MM]` (workspace-only, never under `/api/demo/*`): resolves `target_id` live using `matters.get(tid)["name"]` (for `client`, fallback `"Deleted matter"`) and `_doc_field(tid, "title")` (for `public`, fallback `tid`).
    - `_post_approve(mid)`: validate body keys subset of `{"reviewId", "confirmBudget"}` (`confirmBudget` optional bool, else 400); pass `confirm_budget=bool(body.get("confirmBudget", False))` into `start_send_job` → `matters.begin_send`.

### Part 3: Upgraded Legal Document Ingestion (`harness/doc_extract.py`, new + `harness/matters.py` + `app/server.py`)

Create a focused, standalone stdlib-only module `harness/doc_extract.py` (**zero imports from `harness/matters.py`** to eliminate any circular import):

- **Module boundaries & clean error handling:**
  - Move `_decode`, `_normalise_text`, and `_TextFromHTML` from `harness/matters.py` into `harness/doc_extract.py`, and re-import them into `harness/matters.py` so existing internal callers keep working unchanged.
  - Define `class ExtractError(Exception)` with `(status: int, message: str)` and `ExtractResult(text: str, warnings: list[str])` plus `DOCX_EXTRACT_VERSION = 2` in `harness/doc_extract.py`.
  - `harness/matters.py` imports `doc_extract`, keeps `MAX_DOCX_XML_BYTES = doc_extract.MAX_DOCX_XML_BYTES` as an alias (so `tests/test_matters.py:109` stays green), and converts `doc_extract.ExtractError` into `MatterError(exc.status, exc.message)` inside `extract_document()`.
- **Explicit safety limits and defined behavior:**
  - `MAX_EXTRACTED_CHARS = 12_000_000`: checked on normalized extracted text for **every** text format (`.txt`, `.md`, `.pdf`, `.docx`, `.html`, `.htm`, `.xml`, `.eml`, `.csv`, `.xlsx`) — **refuses with HTTP `422`** (*"Extracted text exceeds the 12,000,000-character limit; split the file into smaller parts."*). Refusing rather than silently truncating prevents quiet loss of trailing legal clauses.
  - `MAX_DOCX_XML_BYTES = 20 * 1024 * 1024` (cumulative across all XML parts read from a `.docx` archive) and `MAX_XLSX_XML_BYTES = 25 * 1024 * 1024` (cumulative across all XML parts read from an `.xlsx` archive): **refuses with HTTP `422`** via `_read_zip_part(zf, name, budget)`, which enforces BOTH `info.file_size` and actual decompressed bytes read against the remaining cumulative budget to defeat forged-header ZIP bombs.
  - `MAX_XLSX_ROWS = 50_000`, `MAX_XLSX_CELLS = 500_000`, `MAX_XLSX_COLS = 100` (per row), `MAX_CSV_ROWS = 50_000`: **truncates cleanly with an explicit extraction warning** naming the limit reached.
  - `MAX_EMAIL_PARTS = 200`: **stops descending further MIME parts with an explicit extraction warning** (*"This email has more than 200 MIME parts; remaining parts were skipped."*).
  - `csv.Error` (malformed quoting, NUL bytes, or fields exceeding Python's `csv.field_size_limit()` of 131,072 chars): **caught and mapped to `ExtractError(422, ...)` → HTTP `422`** so it never surfaces as a 500 server error.
- **Upgraded `.docx` extraction (`extract_docx(data: bytes) -> ExtractResult`):**
  - Parses `word/document.xml` (required; 422 if missing/corrupt).
  - **Recursive XML walker:**
    - Block-level descent recurses through wrapper elements (`w:sdt`/`w:sdtContent`, `w:smartTag`, `w:customXml`, `w:ins`, `w:moveTo`) and skips `w:del` and `w:moveFrom` subtrees completely.
    - For `mc:AlternateContent` (`{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent`): visits **only one branch**—the first `mc:Choice` child if present, otherwise `mc:Fallback`—never both, preventing duplicate text from VML/DrawingML fallbacks.
    - Inline descent inside `<w:p>` recurses through `w:r`, `w:hyperlink`, `w:sdt`/`w:sdtContent`, `w:smartTag`, `w:ins`, `w:moveTo`, and single-branch `mc:AlternateContent`, emitting `<w:t>`, `<w:tab>` (`\t`), `<w:br>`/`<w:cr>` (`\n`), and inline note/comment reference markers while skipping `w:del`, `w:moveFrom`, and `w:instrText`.
    - **Text boxes (`w:txbxContent`):** whenever a paragraph contains a drawing/picture text box (`w:txbxContent` inside the chosen `mc:AlternateContent` branch or directly in `w:pict`/`w:drawing`), extract its inner paragraphs/tables recursively without double-visiting and emit them cleanly after the containing paragraph.
    - **Tables (`<w:tbl>`) & nested tables:** each row `<w:tr>` joins its cell texts `<w:tc>` (recursively extracting inner paragraphs and nested tables, flattening internal newlines within a cell to `; ` or spaces as appropriate) with ` | `, without double-emitting cell paragraphs at the outer level.
  - **Tracked changes & moves:**
    - Counts `<w:ins>`, `<w:del>`, `<w:moveFrom>`, and `<w:moveTo>` across body, tables, footnotes, and endnotes.
    - Keeps `<w:ins>` and `<w:moveTo>` text as active text; skips `<w:del>` and `<w:moveFrom>` subtrees completely (so deleted or moved-from clauses never duplicate or corrupt active text).
    - When any tracked change/move exists, emits warning: `"Contains {total} unaccepted tracked change(s) ({breakdown: insertions, deletions, moves}). Deleted and moved-from text was omitted; review or accept changes in Word if prior language matters."`
  - **Automatic clause numbering (`<w:numPr>` + `word/styles.xml`):**
    - Read optional `word/styles.xml` within the cumulative ZIP budget and build a paragraph style map (`styleId -> (basedOn, direct_num_id)`). Resolve each style's effective `numId` through `w:basedOn` using a visited-set cycle guard.
    - For each paragraph in the document, determine its effective `numId`: a direct `<w:pPr>/<w:numPr>/<w:numId w:val="..."/>` overrides any `numId` inherited from `<w:pStyle w:val="..."/>`.
    - Honour `numId == "0"` (numeric `0`) as **numbering explicitly turned off**, even when the paragraph's style carries numbering.
    - When `word/numbering.xml` is also present (read within the ZIP budget), skip pure `bullet` list definitions when resolvable so warnings focus on numbered clauses/lists; otherwise count all paragraphs with effective non-zero `numId`.
    - When count > 0, emits warning: `"Contains {n} auto-numbered paragraph(s); Word's automatic clause numbers are not stored in the text and are omitted here. Save as PDF in Word if automatic section numbering is needed for citations."`
    - Document this remaining limitation accurately in `app/README.md` and `harness/README.md`.
  - **Sequential 1-based numbering for footnotes, endnotes, and comments:**
    - Never use Word's internal `w:id` (which often starts at `0` for comments or `2` for footnotes after reserved separator IDs) as the visible number.
    - First parse non-separator, non-empty notes from `word/footnotes.xml` and `word/endnotes.xml` (skipping `w:type` in `("separator", "continuationSeparator", "continuationNotice")`) and non-empty comments from `word/comments.xml`.
    - As the body walker encounters `<w:footnoteReference w:id="X"/>`, `<w:endnoteReference w:id="X"/>`, and `<w:commentReference w:id="X"/>` for valid IDs, assign sequential 1-based display numbers (`1, 2, 3, ...`) in **first-reference order**, storing `id -> display_num` per note kind, and emit ` [fn. {display_num}]`, ` [en. {display_num}]`, or ` [comment {display_num}]`.
    - Any valid non-empty footnotes, endnotes, or comments not referenced in the body are assigned the next sequential display numbers after all referenced ones and listed last.
    - Append sections in display-number order:
      - `--- Footnotes ---` / `[Footnote {display_num}] <text>`
      - `--- Endnotes ---` / `[Endnote {display_num}] <text>`
      - `--- Comments ---` / `[Comment {display_num} — Jane Smith, 2026-03-14] <text>` (with warning: `"Contains {n} Word comment(s) (included at the end of the text); check redaction carefully for author names."`)
    - Note in docs that custom footnote symbols/marks and per-section numbering restarts are not reproduced.
  - **Headers & Footers (`word/header*.xml`, `word/footer*.xml`):**
    - Collects non-empty lines, deduplicates in order, ignores bare page-number lines (`^\d+$` or `^page\s+\d+(\s+of\s+\d+)?$`, case-insensitive), and appends under `--- Document Headers & Footers ---` only when substantive text exists.
- **Re-extracting existing `.docx` files without forcing global re-maps (`harness/matters.py` + `app/server.py`):**
  - Keep `PIPELINE_VERSION = 6` unchanged so untouched mapped matters keep their existing `map_hash` and remain askable without a paid re-map.
  - On new `.docx` uploads (`add_file`): store `f["extract_version"] = doc_extract.DOCX_EXTRACT_VERSION` AND `f["text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()` (which `matter_hash` ALREADY hashes under `body["edited"]` only when present!). Thus if a user removes an older `.docx` (which had no `text_sha256`) and re-adds it, `matter_hash` changes and `run_prepare` will **never** take the `"Nothing changed"` shortcut.
  - In `to_wire(m)`: expose `"legacyDocx": (f.get("ext") == ".docx" and (f.get("extract_version") or 0) < doc_extract.DOCX_EXTRACT_VERSION)` and `"extractWarnings": f.get("extract_warnings") or []`.
  - Add `reextract_file(mid: str, fid: str) -> tuple[dict, bool]` in `harness/matters.py` and `POST /api/matters/<id>/files/<fid>/reextract` in `app/server.py`:
    - Validates `mid`/`fid` (404), refuses if active/reapplying (409), refuses if not `.docx` (400), refuses if original `files/<fid>.docx` is missing on disk (409: *"The original file is missing; remove it and add it again."*).
    - Re-extracts from `files/<fid>.docx` via `extract_document(data, ".docx")`.
    - Compares `new_text` with existing `text/<fid>.txt`:
      - Always sets `f["extract_version"] = doc_extract.DOCX_EXTRACT_VERSION`, updates `f["extract_warnings"]` (deleting key if empty), and sets `m["updated_at"] = _now()`.
      - If `new_text != old_text`: overwrites `text/<fid>.txt`, updates `f["chars"] = len(new_text)`, sets `f["text_sha256"] = hashlib.sha256(new_text.encode("utf-8")).hexdigest()` (changing `matter_hash` so `run_prepare` cannot skip!), and calls `_drop_review(mid, m)` (marking `needs_remap`).
      - If `new_text == old_text`: leaves `text_sha256` and `map_status` untouched so plain `.docx` files with no missing elements clear the legacy notice without forcing a paid re-map.
    - Returns `{"changed": changed, "matter": matters.to_wire(m)}`.
- **`.eml` email extraction (`extract_eml(data: bytes) -> ExtractResult`):**
  - Parses via `email.parser.BytesParser(policy=email.policy.default).parsebytes(data)`.
  - Emits non-empty header block (`From`, `To`, `Cc`, `Date`, `Subject`).
  - **Custom structured MIME walker** (does NOT blindly call `msg.walk()`):
    - Tracks visited part count against `MAX_EMAIL_PARTS` (stops with a warning if exceeded).
    - Stops immediately—**without descending**—on any part with `get_content_disposition() == "attachment"`, any nested `message/rfc822` part (depth > 0), or any non-`multipart/*`, non-`text/plain`, non-`text/html` part with a filename:
      - Records its filename (`get_filename()`), or for a nameless `message/rfc822` part extracts its inner `Subject` header as `Attached email: <subject>` (fallback `"attached-email.eml"`).
      - Never merges an attached email's body into the parent email's text.
    - **Per-`multipart/alternative` plain-vs-HTML resolution:**
      - Inside a `multipart/alternative` container: evaluate its child branches independently (recording any attachments inside branches), and choose the non-empty `text/plain` branch if present, otherwise the non-empty `text/html` branch (converted via `_TextFromHTML`).
      - Inside `multipart/mixed`, `multipart/related`, or other non-alternative containers: walk child parts in order and join **all** non-empty inline text segments (whether `text/plain` or HTML converted via `_TextFromHTML`), so a plain-text mail-gateway disclaimer appended after an HTML body in `multipart/mixed` never suppresses the HTML body!
  - If attachments were recorded, appends `Attachments: ...` and adds warning: `"This email lists {n} attachment(s) ({names}). Upload any relevant attachments separately to include their contents."`
  - Raises 422 if neither headers nor body yield usable text.
- **`.csv` extraction (`extract_csv(data: bytes) -> ExtractResult`):**
  - Decodes via `_decode`, parses via `csv.reader` (auto-detecting comma/tab/semicolon via `csv.Sniffer` on a small sample with fallback to `,`).
  - Catches `csv.Error` and raises `ExtractError(422, f"the CSV file could not be read ({exc})")`.
  - Drops completely empty rows, formats each row as ` | `-delimited text (normalizing internal newlines/tabs in cells to spaces), stops cleanly at `MAX_CSV_ROWS` with a truncation warning if exceeded.
- **`.xlsx` extraction (`extract_xlsx(data: bytes) -> ExtractResult`):**
  - Opens via `zipfile.ZipFile` (422 on `BadZipFile` / corrupt XML); every XML part read through `_read_zip_part` sharing the `MAX_XLSX_XML_BYTES` budget.
  - Reads `xl/workbook.xml` + `xl/_rels/workbook.xml.rels` (normalizing relative targets inside `xl/`, rejecting path traversal `..`), extracting:
    - Workbook `date1904` flag (`<workbookPr date1904="1|true"/>`).
    - Ordered sheets with their `name` and visibility `state` (`"visible"` / `"hidden"` / `"veryHidden"`), falling back to sorted `xl/worksheets/sheet*.xml` if rels are absent.
  - **Date, time-of-day, and elapsed-duration rendering (`xl/styles.xml`):**
    - Parses optional `xl/styles.xml`: `<numFmts>` custom format codes (`numFmtId -> formatCode`) and `<cellXfs>` style index list (`xf_idx -> numFmtId`).
    - Classifies each style into `"none"`, `"date"`, `"time"`, `"datetime"`, or `"duration"`:
      - Built-in `numFmtId`: date (`14–17, 27–36, 50–58`), time-of-day (`18–21, 45, 47`), datetime (`22`), elapsed duration (`46`, i.e., `[h]:mm:ss`).
      - Custom `formatCode`: strip quoted literals `"..."`, backslash escapes, and non-elapsed bracketed tokens (`[Red]`, `[$-409]`, `[>=100]`); if `[h]`, `[m]`, or `[s]` (case-insensitive) is present → `"duration"`; otherwise classify date tokens (`y`/`d`/date-`m`) and time tokens (`h`/`s`/`am/pm`/time-`m`) into `"date"`, `"time"`, or `"datetime"`.
    - Rendering numeric serial `<v>` (always checking `math.isfinite(serial)` and catching `ValueError`/`OverflowError` so a single bad cell never crashes an upload):
      - `"duration"`: compute `total_sec = round(abs(serial) * 86400)` (rounding to nearest whole second BEFORE `divmod` so floating-point noise never yields `05:59:59`), prefix `"-"` if negative, and render total elapsed `HH:MM:SS` (e.g., `1.25` → `"30:00:00"`, `0.25` → `"06:00:00"`).
      - `"time"`: compute `total_sec = round(serial * 86400) % 86400` and render `HH:MM:SS` (e.g., `0.375` → `"09:00:00"`).
      - `"date"` / `"datetime"`: convert ONLY finite serials within Excel's valid range—`1 <= serial < 2958466` for the 1900 system (1900-01-01 through 9999-12-31, with Lotus 1-2-3 leap-year offset: integer day `>= 60` from `1899-12-30`, `1..59` from `1899-12-31`) and `0 <= serial < 2957004` for the 1904 system (1904-01-01 through 9999-12-31)—rounding fractional seconds cleanly (carrying `86400` seconds into the next day and checking against `9999-12-31`) to render `YYYY-MM-DD` or `YYYY-MM-DD HH:MM:SS`.
      - If a `"date"` or `"datetime"` cell holds a serial outside the valid range (including `0`, negative values in the 1900 system, or values past `9999-12-31`) or raises `ValueError`/`OverflowError`, keep the raw `<v>` text and increment an `invalid_date_cells` counter; emit one counted warning per workbook when `invalid_date_cells > 0`: `"{n} date cell(s) held values that are not valid dates and are shown as raw numbers."`
    - Leaves ordinary numeric/currency/percentage cells untouched as plain numbers.
    - If `xl/styles.xml` is unreadable or a numeric cell references an out-of-range `s` style index, keeps the raw `<v>` and adds a warning (`"Some spreadsheet cell styles could not be resolved; numeric date values may appear as Excel serial numbers."`).
  - **Hidden sheets, rows, and columns:**
    - Tracks `hidden_sheets`, `hidden_rows`, and `hidden_cols` (from `<cols><col min=".." max=".." hidden="1|true"/></cols>` and `<row hidden="1|true">`).
    - Includes hidden content (never silently dropping evidence), labels hidden sheet headers (`=== Sheet: Costs (hidden) ===` or `(very hidden)`), prefixes hidden rows with `[hidden row] `, and emits a clear extraction warning summarizing counts of hidden sheets, hidden rows, and hidden columns whenever any exist.
  - Reads `xl/sharedStrings.xml` (optional; handles rich text `<si>` with multiple `<r><t>` runs and plain `<si><t>`).
  - Preserves column alignment via cell refs (`A1`, `C1` → empty slot for `B1`, capped at `MAX_XLSX_COLS = 100` with a warning if truncated). Supports `s`, `inlineStr`, `b` (`TRUE`/`FALSE`), `str`/`e`/numeric `<v>`.
  - Tracks `<f>` formula cells lacking cached `<v>` values and warns: `"{n} formula cell(s) had no saved value; re-save the workbook in Excel or LibreOffice if calculated values are needed."`
  - Emits each non-empty sheet with `=== Sheet: <name> ===` (plus `(hidden)` suffix if hidden) followed by ` | `-delimited rows. Stops cleanly with a warning if `MAX_XLSX_ROWS` or `MAX_XLSX_CELLS` is reached.
- **Supported extensions & `.msg` refusal (`harness/matters.py`):**
  - Update `TEXT_EXTENSIONS = (".txt", ".md", ".pdf", ".docx", ".html", ".htm", ".xml", ".eml", ".csv", ".xlsx")`.
  - In `file_ext(name)`: if `ext == ".msg"`, raise `MatterError(415, "Outlook .msg files are not supported yet; save the email as .eml or PDF and upload that.")`.
  - In `infer_category(name)`: if `ext in (".eml", ".xlsx", ".csv")` and no earlier keyword matched (note `"schedule"` already matches `"Contract / Agreement"`), return `"Discovery / Exhibits"`.
  - `extract_text(data, ext)` stays backward-compatible (returns `str`), while `extract_document(data, ext)` returns `ExtractResult(text, warnings)` used by `classify()` and `add_file()`.

### Part 4: Editable File Categories & Extracted-Text File Preview (`harness/matters.py` + `app/server.py`)

- **Editable file category (`harness/matters.py` + `app/server.py`):**
  - Add `update_file(mid: str, fid: str, *, skip_redaction=UNSET, category=UNSET) -> dict` in `harness/matters.py` (keep `set_file_redaction` delegating to `update_file` for backwards compatibility):
    - Validates `fid` (`FILE_ID`, else 404).
    - Validates `skip_redaction` is `bool` when provided (else 400).
    - Validates `category` is in `CATEGORIES` (excluding `intake.CATEGORY`) when provided (else 400).
    - Under `lock(mid)`: refuses if active (`_refuse_if_active`); loads matter; finds file (else 404).
    - Refuses changing `category` or setting `skip_redaction=True` on an intake file (`409`).
    - If neither field actually changed, returns `m` untouched (keeping any live review).
    - Otherwise updates the changed field(s), calls `_drop_review(mid, m)` (discarding any stale review and setting `map_status = "needs_remap"`), updates `updated_at`, saves, and returns `m`.
  - Update `_patch_file` in `app/server.py:1410-1414`:
    - Accepts any non-empty subset of `{"skipRedaction", "category"}` (400 if empty or any unexpected key — preserving `tests/test_redaction_control.py:509-514`).
    - Calls `matters.update_file(...)` and returns `{"matter": matters.to_wire(m)}`.
- **Extracted-text file preview (`harness/matters.py` + `app/server.py`):**
  - Add `file_text_window(mid: str, fid: str, start: int = 1, count: int = 200, query: str | None = None) -> dict` in `harness/matters.py`:
    - Validates `mid` and `fid` (`404` if invalid or missing).
    - Checks `text_status(f) == "ready"` (`409` if `"reading"` or `"failed"`).
    - Reads `_inside(folder, f"text/{fid}.txt")`.
    - **Splits strictly on `"\n"`** (`lines = text.split("\n")`; if `lines and lines[-1] == ""`: `lines.pop()`) — NEVER `splitlines()`, so line numbers match `/api/document` (`run_branches.py:187`), `gate_documents` (`matters.py:1735`), and `align_rows` (`matters.py:2769`) even when text contains `\x0c` or `\u2028`.
    - Clamps `start` to `[1, max(1, total)]` and `count` to `[1, 1000]`.
    - Returns `{ fileId, name, category, ext, chars, total, first, last, lines, extractWarnings, hasRaw: ext in RAW_TYPES }`.
    - When `query` is provided (stripped, 1..200 chars; 400 if > 200 chars): performs case-insensitive search across all lines and includes `matches: [{ line: int, text: str }]` (capped at 100 matches, plus `matchesTotal: int`), where each line text is trimmed cleanly around the hit (max 240 chars).
  - Add `GET /api/matters/<id>/files/<fid>/text` in `app/server.py` (workspace-only, enforces `_host_ok`/`_origin_ok`, validates `from`/`count` as whole numbers just like `_get_document`, returns `Cache-Control: no-store`).

### Part 5: Frontend UI & Pure Helpers (`app/web/`)

1. **Pure helper modules (zero imports, testable with `node --test`):**
   - Extend `app/web/src/lib/spend.ts`:
     - Keep `computeSpendSummary` intact (`app/web/tests/spend.test.mjs` stays green).
     - Add `formatUsd(usd: number | null | undefined): string`:
       - `0` or non-finite / `<= 0` → `"$0.00"`
       - `0 < usd < 0.0001` → `"<$0.0001"`
       - `0.0001 <= usd < 0.01` → `'$' + usd.toFixed(4)` (e.g., `0.004` → `"$0.0040"`)
       - `usd >= 0.01` → `'$' + usd.toFixed(2)` (e.g., `0.01` → `"$0.01"`, `12.5` → `"$12.50"`)
     - Add `parseBudgetInput(raw: string, maxUsd = 100_000): number | null`:
       - Trims `raw`; empty string returns `null` (so clearing the field never accidentally turns a cap off).
       - Parses `Number(trimmed)`; rejects `NaN`, non-finite, `< 0`, or `> maxUsd` by returning `null`.
       - Returns `Math.round(n * 100) / 100` (only an explicitly entered `"0"` returns `0`).
     - Add `budgetStatus(mtdUsd: number, estimatedUsd: number, budgetUsd: number, enforcement: "warn" | "block")` returning `{ exceeded, blocked, warnOnly, projectedUsd, remainingUsd, pct }`.
   - Create `app/web/src/lib/settingsMigration.ts` (zero imports):
     - Exports `buildMigrationPatch(raw: Record<string, unknown> | null, version: 1 | 2): Partial<ServerSettingsPatch> | null`.
     - Validates each field independently against the server schema (`localModel` regex/length + explicitness rules, `contextWindow` in `[32768, 65536, 131072]`, finite `monthlyBudgetUsd` in `[0, 100000]`, `budgetEnforcement` in `["warn", "block"]`), silently dropping out-of-range fields and stripping legacy client-only keys (`strictRedactionCheck`, `localModelExplicit`) so one stale browser value never causes a 400 loop. Returns `null` when nothing non-default needs migrating.
   - Extend `app/web/src/lib/matters.ts`:
     - Update `ACCEPTED_FILES` to include `.eml,.csv,.xlsx`.
     - Add `EDITABLE_CATEGORIES` (the 5 user-assignable `CATEGORIES`, excluding `"Client's Statement of Facts"`).
     - Add `extractWarnings?: string[]` and `legacyDocx?: boolean` to `CaseFileItem`, `estimatedSendTokens?: number` and `estimatedCostUsd?: number` to `ReviewSummary`.
     - Add `updateFile(matterId, fileId, patch: { skipRedaction?: boolean; category?: FileCategory })`, `reextractFile(matterId, fileId)`, and `fetchFileText(matterId, fileId, opts?: { from?: number; count?: number; q?: string })`.
     - Update `approveMatter(matterId, reviewId, opts?: { confirmBudget?: boolean })` to pass `confirmBudget` when confirmed, and preserve `409` `code === "budget_exceeded"` errors cleanly (only rewriting `404` or `409` with `code !== "budget_exceeded"` to `"The redaction changed since you opened it; review it again."`).
2. **Server-backed settings & real spend ledger (`app/web/src/lib/settings.ts`, `app/web/src/lib/api.ts`, `app/web/src/lib/types.ts`, `app/web/src/components/SettingsView.tsx`, `app/web/src/App.tsx`):**
   - Remove unused `strictRedactionCheck` and redundant `localModelExplicit` from `LocalSettings` (the server's `localModel === ""` unambiguously means `"use server default"`). `LocalSettings` matches `ServerSettings`: `{ localModel, contextWindow, monthlyBudgetUsd, budgetEnforcement }`.
   - Add `fetchSettings()`, `patchSettings(patch)`, `fetchUsage(month?)` to `app/web/src/lib/api.ts` and corresponding types (`ServerSettings`, `UsageSummary`, `UsageEntry`, `UsageMatterBreakdown`, `FileTextWindow`) to `app/web/src/lib/types.ts`.
   - Update `useLocalSettings(scope)` in `app/web/src/lib/settings.ts`:
     - In `workspace` scope, loads from `GET /api/settings` via TanStack Query and saves edits via `PATCH /api/settings` (updating cache, invalidating `["settings"]` and `["env"]`, and returning the promise so callers can handle errors).
     - One-time migration (guarded by a ref so it runs at most once per session): if `GET /api/settings` returns `persisted === false` and `localStorage` holds legacy `localmemo-settings-v2` / `incamera-settings-v1` data, builds the patch with `buildMigrationPatch(...)` and sends `PATCH /api/settings`. On failure, keeps `localStorage` intact and surfaces a toast error.
     - In `demo` scope, never calls `/api/settings` or `/api/usage`.
   - Do **not** pass `contextWindow` in `startAskJob` (`AskChatView.tsx` / `api.ts`); the server reads `config.context_window()` directly.
   - Update `SettingsView.tsx`:
     - Remove `SAMPLE_SPEND_LEDGER` completely.
     - Under **Local context window**, clarify in `FieldDescription`: *"Used for local research and follow-ups (each statutory unit is read in a fresh context). Redaction and OCR checks always use 8,192 tokens."*
     - In `demo` scope, show a quiet read-only notice on the Settings & Spend cards instead of fake data.
     - In `workspace` scope, query `GET /api/usage` and render:
       - Real Month-to-Date total (formatted via `formatUsd`, with *"Estimated USD"* subtitle and configured per-million rates footnote), Public law maps spend/count, and Client matter maps spend/count.
       - **Monthly spend cap editor:** keep the typed text in local draft state (`budgetDraft`, synced whenever `settings.monthlyBudgetUsd` changes) and commit ONLY on `onBlur` or pressing `Enter` (never on every keystroke). Parse with `parseBudgetInput(budgetDraft)`: if `null` (empty or invalid), treat as no change and restore the saved value (so clearing the box never accidentally saves `0` and disables a hard cap); only an explicitly entered `0` turns the cap off. If `PATCH /api/settings` fails, show an error toast and restore `budgetDraft` to the saved value. Pair with the **Soft warning / Hard block** enforcement selector.
       - Per-matter breakdown for the current month (when non-empty), formatted via `formatUsd`.
       - Recent Savant API call ledger showing Date, Matter, Operation, Tokens (input + output), and Est. Cost (`formatUsd`) — or a clean empty state (*"No Savant mapping calls recorded yet. Local research and follow-ups cost nothing."*) when empty.
3. **Pre-send cost estimate & budget guard (`app/web/src/components/ReviewDialog.tsx`):**
   - Display `~${formatUsd(summary.data.estimatedCostUsd)} est. (input only; output is extra)` alongside outbound characters/tokens in the review footer when `estimatedCostUsd` is present.
   - Fetch `GET /api/usage` while the dialog is open to compute `budgetStatus(mtdUsd, estimatedCostUsd, settings.monthlyBudgetUsd, settings.budgetEnforcement)`.
   - When `exceeded`:
     - In `"warn"` mode: show an inline budget warning callout (noting projected MTD input estimate vs cap, and that output tokens are extra) with a checkbox *"Proceed above my monthly cap of $X"* that passes `confirmBudget: true` on Approve. Also handle a `409 budget_exceeded` server response gracefully (e.g., if a concurrent send ran meanwhile) by surfacing the warning and letting the user confirm.
     - In `"block"` mode: show an inline callout explaining the hard monthly cap was reached and disable **Approve and send**, directing the user to adjust the cap in **Settings**.
4. **Editable file categories, legacy `.docx` re-extraction, extraction warnings & file preview (`app/web/src/components/MatterDetailView.tsx`, new `app/web/src/components/FilePreviewDialog.tsx`):**
   - On each non-intake client-matter file row in `MatterDetailView.tsx`:
     - Add a compact category `<select>` (`EDITABLE_CATEGORIES`, disabled while `busy`) next to the `Redact` / `Send as is` select.
     - **Mapped-matter confirmation:** when `matter.mapStatus === "mapped"` (or `matter.hasMap && matter.askable`), changing a category opens a confirmation dialog before calling `PATCH`: *"Questions will be unavailable until you prepare and map again, which is a paid Savant call. Changing the category back and preparing again restores your existing map without a new call."* When not mapped, apply immediately.
     - When `f.legacyDocx` is true: show a subtle notice (*"Read by an older version; tables, footnotes and comments may be missing."*) with a **"Read again"** button calling `POST /api/matters/<id>/files/<fid>/reextract` (confirming first if `matter.mapStatus === "mapped"`, since newly found text will require re-mapping; reporting via toast whether new text was found or the text was unchanged).
     - Show `f.extractWarnings` cleanly beneath the file metadata as subtle amber warning lines (tracked changes/moves, comments, auto-numbering omission, unextracted email attachments, missing formula values, hidden spreadsheet content, out-of-range date values, or unresolved date styles).
     - Make the filename clickable (plus a **Preview** icon button) for any file with `textStatus === "ready"` to open `FilePreviewDialog`.
   - Create `FilePreviewDialog.tsx`:
     - Displays numbered extracted lines from `GET /api/matters/<id>/files/<fid>/text`, extraction warnings banner (if any), an in-file search box (`?q=...` jumping straight to any matched line window), Load earlier / Load more pagination buttons, and (when `hasRaw` is true, e.g. PDF/image) an **"Open original"** link pointing to `/api/matters/<id>/files/<fid>/raw`.

### Part 6: Docs

- Update `app/web/BACKEND_TODO.md`: mark §6 complete and note where `settings.json` and `runs/usage.jsonl` live.
- Update `app/README.md` and `harness/README.md`: document `settings.json`, `runs/usage.jsonl`, default SubQ Savant 1.5 pricing and env overrides, CLI spend recording policy (`build_map.py`/`build_terms.py` record only; `map_private_test.py` excluded), `/api/settings`, `/api/usage`, budget caps, `contextWindow` scope (research/follow-ups vs fixed 8,192 redaction/OCR), `.docx` extraction capabilities and remaining limits (automatic clause numbering omitted; custom footnote symbols and per-section restarts not reproduced), `"Read again"` for older `.docx` files, `.eml`/`.csv`/`.xlsx` support (including date/time/duration rendering, invalid-date warnings, and hidden-content warnings), editable categories, and extracted-text file preview.

## Tests & Verification

### Suite-Wide Test Isolation (mandatory before/alongside feature tests)

- Redirect `settings_store.SETTINGS_PATH` and `usage_ledger.LEDGER_PATH` to temporary paths inside `self.tmp` (and call `usage_ledger.clear_reservations()` in `tearDown`) in:
  - `tests/test_matters.py` `Base.setUp` / `tearDown` (covers `test_matters.py`, `test_continue_map.py`, and `test_redaction_control.py`),
  - `tests/test_matter_ask.py` `Store.setUp` / `tearDown`,
  - `tests/test_setup.py` `OllamaHost.test_local_model_order` (redirecting `SETTINGS_PATH` to a non-existent temp path),
  - Every other test class in `tests/` that calls `run_send`, `begin_send`, `config.local_model`, `config.context_window`, or `server.Handler` (audit all files in `tests/`).
- Verify that the real `settings.json` and `runs/usage.jsonl` in the repo root are untouched (absent or unchanged mtime/contents) after running the full `unittest` suite.

### Automated Python tests (`tests/test_settings_spend_and_ingestion.py`, new — stdlib `unittest`)

1. **Settings store & wiring (`harness/settings_store.py`, `harness/config.py`, `app/server.py`):**
   - Defaults when `settings.json` does not exist (`persisted=False`); atomic write with mode `0600` (POSIX) and reload (`persisted=True`), including when the parent folder does not yet exist.
   - Validation rejects unknown keys, bad model names (`..`, spaces, slashes), unsupported `contextWindow` (`12345`, `True`), negative/NaN/bool `monthlyBudgetUsd`, invalid `budgetEnforcement`.
   - `config.local_model()` precedence: `settings.json` `localModel` > `LOCALMEMO_MODEL` env > recommendation > fallback; `config.server_default_model()` ignores `settings.localModel`; `matters.names_model_name_default()` inherits Settings' `localModel` unless `SAVANT_NAMES_MODEL` is set; no circular import when importing `config` or `settings_store` in either order.
   - `app/server.py` `GET`/`PATCH /api/settings`: enforces Host/Origin, rejects `/api/demo/settings` (404), wires persisted `contextWindow` into `_local_model()` on both `start_job` and `start_followup` without reading `contextWindow` from `POST /api/ask`.
   - Redaction model race test: changing `settings.json` `localModel` between `start_map_job` resolution and the redaction factory call still runs the factory with the pinned model name matching `review["names_model"]`.
2. **Savant usage ledger, CLI hooks & budget guard (`harness/usage_ledger.py`, `harness/matters.py`, `harness/build_map.py`, `harness/build_terms.py`, `app/server.py`):**
   - Pin default pricing rates: `DEFAULT_INPUT_USD_PER_M == 0.10`, `DEFAULT_OUTPUT_USD_PER_M == 0.50`, `DEFAULT_CACHED_INPUT_USD_PER_M == 0.01`, and verify example calculation (`42310` input + `4120` output + `0` cached = `0.006291`).
   - `record(...)` into a path whose parent directory does not yet exist creates the directory before acquiring the file lock and writes the entry cleanly.
   - `extract_usage` handles dicts, SDK objects, cached tokens, reasoning tokens, and `None`; `estimate_cost_usd` does not double-count cached input or reasoning output tokens and honors env overrides.
   - `run_send` logs ledger entries for: (a) normal client mapping (`client_map`), (b) pause-to-ask clarifying questions (`client_questions`), and (c) resumed mapping (`client_resume`), with **zero PII / matter name / document text** written to `usage.jsonl`.
   - Continuation review stores `estimated_send_tokens` matching the continuation payload size and uses it in both `_review_summary` and `begin_send`.
   - Fail-safe ledger test: a ledger recorder raising `ValueError` during `run_send` emits a `"Spend was not recorded"` log event while still saving `map.json` and marking the matter `"mapped"`.
   - `bm.call_json` invokes `on_usage` on every completed call (including retry attempts) and updates a two-key `stats = {"input_tokens": 0, "output_tokens": 0}` dict safely (no `KeyError`) when `usage` includes `cached_tokens` and `reasoning_tokens`.
   - `GET /api/usage` aggregates MTD vs all-time, splits public vs client, resolves live matter names (and `"Deleted matter"` after deletion), validates `?month=YYYY-MM`.
   - Budget enforcement in `POST /api/matters/<id>/approve`:
     - `monthlyBudgetUsd == 0` never blocks.
     - `"warn"` mode refuses with `409` (`code="budget_exceeded"`) without `confirmBudget: true` (leaving the staged review intact!), and succeeds when `confirmBudget: true` is sent.
     - `"block"` mode refuses with `409` even when `confirmBudget: true` is sent, leaving the staged review intact.
     - **Concurrent approval reservation & deadlock-timeout test:** run in a bounded worker thread (`join(timeout=5)` so a lock deadlock fails cleanly instead of hanging): two matters each fitting alone under a `"block"` cap but exceeding it together — first `begin_send` succeeds, second fails with `409 budget_exceeded` while first is in flight, and failing `_savant_client()` releases the reservation so the second can proceed.
3. **Document ingestion (`harness/doc_extract.py` & `harness/matters.py`):**
   - Import order check: `doc_extract` imports cleanly with zero dependency on `matters`, and `matters.MAX_DOCX_XML_BYTES` remains an alias to `doc_extract.MAX_DOCX_XML_BYTES`.
   - `.docx` fixtures built in memory via `zipfile`:
     - Body paragraphs, table cell separation (` | `), nested tables, hyperlinks, substantive headers/footers (ignoring bare page numbers).
     - Sequential note & comment numbering: a `.docx` whose first real footnote has `w:id="2"` (after separator IDs `0` and `1`) and whose first comment has `w:id="0"` renders inline `[fn. 1]` / `[comment 1]` and appended `[Footnote 1]` / `[Comment 1 — author, date]`, with unreferenced notes listed last, endnotes supported, and comments warning emitted.
     - Tracked changes & moves: `<w:ins>` and `<w:moveTo>` kept, `<w:del>` and `<w:moveFrom>` omitted (moved clause appears once, not twice), warning emitted.
     - Wrapper elements: content control (`w:sdt`/`w:sdtContent`) inside a table cell, text box (`w:txbxContent`) inside `mc:AlternateContent` with both `mc:Choice` and `mc:Fallback` (text extracted once, not duplicated).
     - Automatic numbering (`<w:numPr>` + `word/styles.xml`): (a) direct `<w:numPr>` emits warning, (b) heading numbered only through its style (`word/styles.xml` including `w:basedOn`) emits warning, (c) paragraph inheriting a numbered style with direct `<w:numPr><w:numId w:val="0"/></w:numPr>` (numbering turned off) does NOT trigger the warning.
     - ZIP-bomb size cap (`MAX_DOCX_XML_BYTES`) raises `422`.
   - Re-extraction & `matter_hash` tests:
     - Legacy `.docx` in an already-mapped matter (no `extract_version`, no `text_sha256`) keeps its exact `map_hash` (`askable == True`) and reports `legacyDocx == True`.
     - Calling `reextract_file` on a legacy `.docx` with footnotes/tables updates text, sets `extract_version` + `text_sha256`, drops review / sets `needs_remap`, and `run_prepare` does **not** take the `"Nothing changed"` path.
     - Calling `reextract_file` on a plain legacy `.docx` whose text is unchanged upgrades `extract_version`, clears `legacyDocx`, and keeps `map_status == "mapped"`.
     - Removing a legacy `.docx` and re-adding the same file sets `extract_version` + `text_sha256` so `run_prepare` does **not** take the `"Nothing changed"` path.
   - `.eml` fixtures: headers (`From`/`To`/`Date`/`Subject`), `multipart/alternative` preferring `text/plain` over `text/html`, HTML-only fallback, `multipart/mixed` with an HTML body followed by a plain-text disclaimer footer extracting **both** parts, binary attachment listing + warning, and an email with an attached `message/rfc822` email verifying the attached email is listed as an attachment and its body is NOT merged into the parent text.
   - `.csv` fixtures: comma and semicolon parsing, blank row skipping, row limit warning, and a `>131,072`-character field raising `csv.Error` mapped cleanly to `422` (never 500).
   - `.xlsx` fixtures built in memory via `zipfile`: multi-sheet ordering via `workbook.xml` + `.rels`, shared strings, inline strings, booleans, sparse columns (`A1` + `C1`), missing cached formula value warning, **dates/times/durations** (built-in `numFmtId=14`, custom `yyyy-mm-dd`, 1904 workbook `date1904="1"`, elapsed duration `1.25` with `[h]:mm` and built-in `46` rendering `"30:00:00"`, ordinary time-of-day `0.375` rendering `"09:00:00"`, ordinary number untouched, unresolved style index warning, and **out-of-range date serials `0`, `-5`, and `99999999`** kept as raw numbers with one counted warning while extracting the rest of the sheet), and a **hidden sheet** (plus hidden row/column) verifying `(hidden)` label and warning.
   - `MAX_EXTRACTED_CHARS` limit refusal (`422`) and `.msg` upload refusal (`415` with `.eml`/PDF guidance).
4. **Editable categories & file preview (`harness/matters.py` & `app/server.py`):**
   - `PATCH /api/matters/<id>/files/<fid>` accepts `{"category": "Statute / Regulation"}`, `{"skipRedaction": True}`, or both; rejects `{}` or unknown keys with `400` (keeping `test_redaction_control.py` green); refuses changing intake file category with `409`; changing category invalidates pending review and marks a mapped matter `needs_remap`.
   - `GET /api/matters/<id>/files/<fid>/text` returns windowed numbered lines, supports `?from=`/`?count=` and `?q=` search matches, splits strictly on `"\n"` (verified with a text containing `\x0c` and `\u2028` matching `/api/document` line numbering), returns `409` for `"reading"`/`"failed"` OCR files, `404` for unknown IDs, and `Cache-Control: no-store`.

### Automated Frontend tests (`app/web/tests/`)

- Extend `app/web/tests/spend.test.mjs` to test:
  - `formatUsd` on `0`, `0.00001`, `0.004`, `0.01`, and `12.5`.
  - `parseBudgetInput` on `""`, `"   "`, `"0"`, `"25.50"`, `"-5"`, `"100001"`, and `"abc"`.
  - `budgetStatus` across under-cap, disabled cap (`0`), `"warn"` exceeded, and `"block"` exceeded.
- Add `app/web/tests/settings.test.mjs` testing `buildMigrationPatch` (valid v2 values, v1 `"qwen3.5:4b"` dropped as automatic default, mixed valid + out-of-range fields dropping only invalid ones, stripping legacy `strictRedactionCheck` and `localModelExplicit`, returning `null` for defaults).
- Run full verification suite:
  - `.venv/bin/python -m unittest discover -s tests` (including `test_public_docs.py`, `test_redaction_control.py`, `test_setup.py`, `test_matters.py`, `test_matter_ask.py`, `test_continue_map.py`, and confirming real `settings.json` / `runs/usage.jsonl` are untouched)
  - `node --test app/web/tests/*.test.mjs`
  - `pnpm --dir app/web exec tsc --noEmit`
  - `pnpm --dir app/web run build`
